/* =========================================================
   Bloom & Bite Cafe — Frontend-Only UI Scripts (Demo Mode)
   Aligned with Bloom_and_Bite_Final_Footer_Styled.pdf
   Currency: INR (₹) | Storage: browser localStorage only
   ========================================================= */

(function () {
    "use strict";

    var currentUser = null;
    var pendingAuthAction = null;
    var resumeCheckoutModal = null;
    var directCheckoutItem = null;
    var currentCart = { items: [], item_count: 0, subtotal_amount: "0.00" };
    var customerOrders = [];
    var customerReservations = [];
    var customerEvents = [];
    var customerNotifications = [];
    var customerUnreadCount = 0;
    var customerFeedback = [];
    var eligibleFeedbackOrders = [];
    var publicFeedback = [];
    var cafeTables = [];
    var eventPackages = [];
    var floorAvailability = { guest_count: 2, recommended_table_id: null, tables: [] };
    var checkoutServiceType = "DINE_IN";
    var checkoutGuestCount = 2;
    var checkoutSelectedTableId = null;
    var activeDiningSession = null;
    var myTableState = { active: false, session: null, service_requests: [] };
    var customerWaitlist = [];
    var pendingQrToken = (typeof URLSearchParams !== "undefined")
        ? (new URLSearchParams(window.location.search).get("table_qr") || "")
        : "";
    var pendingSessionQrToken = (typeof URLSearchParams !== "undefined")
        ? (new URLSearchParams(window.location.search).get("session_qr") || "")
        : "";

    function performSessionQrJoin(token) {
        if (!token) { return; }
        apiRequest("POST", "/api/v1/floor/session-join/", { session_qr: token })
            .then(function (sess) {
                activeDiningSession = sess;
                checkoutServiceType = "DINE_IN";
                checkoutSelectedTableId = sess.table_id;
                pendingSessionQrToken = "";
                if (window.history && window.history.replaceState) {
                    window.history.replaceState({}, document.title, window.location.pathname);
                }
                return fetchMyTable().then(function () {
                    activeActivityTab = "table";
                    renderActivityDrawer();
                    openOverlay("#bbActivityOverlay");
                    showToast("Joined " + sess.table_label + "! You can now order without a PIN.");
                });
            })
            .catch(function (err) {
                showToast(err.message || "Unable to join dining session.");
            });
    }
    var checkoutAvailabilityTimer = null;
    var checkoutHoldTimer = null;
    var myTableElapsedTimer = null;
    var checkoutOrderCreatedForHold = false;
    var floorAvailabilityInFlight = false;

    function isDemoEnabled() {
        return window.BB_DEMO_MODE !== false;
    }

    function getCookie(name) {
        var cookies = document.cookie ? document.cookie.split(";") : [];
        for (var i = 0; i < cookies.length; i++) {
            var c = cookies[i].trim();
            if (c.indexOf(name + "=") === 0) {
                return decodeURIComponent(c.slice(name.length + 1));
            }
        }
        return "";
    }

    function ensureCsrfCookie() {
        if (getCookie("csrftoken")) {
            return Promise.resolve(getCookie("csrftoken"));
        }
        return fetch("/api/v1/auth/csrf/", { credentials: "same-origin" })
            .then(function () { return getCookie("csrftoken"); })
            .catch(function () { return ""; });
    }

    function extractApiError(payload, fallback) {
        if (payload && payload.detail) {
            return String(payload.detail);
        }
        if (payload && payload.error) {
            if (payload.error.details && typeof payload.error.details === "object") {
                var firstKey = Object.keys(payload.error.details)[0];
                if (firstKey) {
                    var val = payload.error.details[firstKey];
                    return Array.isArray(val) ? String(val[0]) : String(val);
                }
            }
            if (payload.error.message) {
                return String(payload.error.message);
            }
        }
        return fallback || "Request failed. Please try again.";
    }

    function apiRequest(method, url, body) {
        return ensureCsrfCookie().then(function (csrfToken) {
            var opts = {
                method: method,
                credentials: "same-origin",
                headers: { "Content-Type": "application/json" }
            };
            if (method !== "GET" && method !== "HEAD" && csrfToken) {
                opts.headers["X-CSRFToken"] = csrfToken;
            }
            if (body !== undefined) {
                opts.body = JSON.stringify(body);
            }
            return fetch(url, opts).then(function (res) {
                return res.json().catch(function () { return {}; }).then(function (data) {
                    if (!res.ok) {
                        throw new Error(extractApiError(data, "Request failed (" + res.status + ")."));
                    }
                    return data;
                });
            });
        });
    }

    function fetchCurrentUser() {
        return fetch("/api/v1/auth/session/", { credentials: "same-origin" })
            .then(function (res) { return res.ok ? res.json() : null; })
            .then(function (data) {
                currentUser = (data && data.authenticated && data.role === "customer") ? data.customer : null;
                updateAuthNavbarState();
                return currentUser;
            })
            .catch(function () {
                currentUser = null;
                updateAuthNavbarState();
                return null;
            });
    }

    function fetchTables() {
        return fetch("/api/v1/tables/", { credentials: "same-origin" })
            .then(function (res) { return res.ok ? res.json() : []; })
            .then(function (data) {
                cafeTables = data || [];
                var $coTable = $("#coTable");
                if ($coTable.length && cafeTables.length) {
                    var opts = cafeTables.map(function (t) {
                        return '<option value="' + t.id + '">' + esc(t.table_label) + ' (' + t.capacity + ' seats)</option>';
                    }).join("") + '<option value="COUNTER_PICKUP">Counter Pickup</option>';
                    $coTable.html(opts);
                }
                return cafeTables;
            })
            .catch(function () { return []; });
    }

    function formatDurationHMS(isoStart) {
        if (!isoStart) { return "00:00:00"; }
        var diffSec = Math.max(0, Math.floor((Date.now() - Date.parse(isoStart)) / 1000));
        var h = Math.floor(diffSec / 3600);
        var m = Math.floor((diffSec % 3600) / 60);
        var s = diffSec % 60;
        return (h < 10 ? "0" : "") + h + ":" + (m < 10 ? "0" : "") + m + ":" + (s < 10 ? "0" : "") + s;
    }

    function stopCheckoutTimers() {
        if (checkoutAvailabilityTimer) {
            clearInterval(checkoutAvailabilityTimer);
            checkoutAvailabilityTimer = null;
        }
        if (checkoutHoldTimer) {
            clearInterval(checkoutHoldTimer);
            checkoutHoldTimer = null;
        }
    }

    function fetchMyTable() {
        if (!currentUser) {
            myTableState = { active: false, session: null, service_requests: [] };
            customerWaitlist = [];
            return Promise.resolve(myTableState);
        }
        return Promise.all([
            fetch("/api/v1/my-table/", { credentials: "same-origin" })
                .then(function (res) { return res.ok ? res.json() : { active: false, session: null, service_requests: [] }; })
                .catch(function () { return { active: false, session: null, service_requests: [] }; }),
            fetch("/api/v1/waitlist/", { credentials: "same-origin" })
                .then(function (res) { return res.ok ? res.json() : { results: [] }; })
                .catch(function () { return { results: [] }; })
        ]).then(function (pair) {
            myTableState = pair[0] || { active: false, session: null, service_requests: [] };
            customerWaitlist = (pair[1] && pair[1].results) || [];
            if (myTableState.active && myTableState.session) {
                activeDiningSession = myTableState.session;
                if (activeDiningSession.table_id) {
                    checkoutSelectedTableId = activeDiningSession.table_id;
                }
            } else if (activeDiningSession && activeDiningSession.status !== "HOLD") {
                activeDiningSession = null;
            }
            if ($("#bbActivityOverlay").hasClass("is-open") && activeActivityTab === "table") {
                renderActivityDrawer();
            }
            return myTableState;
        });
    }

    function fetchFloorAvailability(guestCount) {
        if (floorAvailabilityInFlight) { return Promise.resolve(floorAvailability); }
        floorAvailabilityInFlight = true;
        var gc = Number(guestCount || checkoutGuestCount || 2);
        return fetch("/api/v1/floor/availability/?guest_count=" + encodeURIComponent(gc), { credentials: "same-origin" })
            .then(function (res) { return res.ok ? res.json() : null; })
            .then(function (data) {
                if (data && Array.isArray(data.tables)) {
                    floorAvailability = data;
                }
                return floorAvailability;
            })
            .catch(function () { return floorAvailability; })
            .finally(function () {
                floorAvailabilityInFlight = false;
            });
    }

    function floorStatusBadgeLabel(status) {
        var map = {
            AVAILABLE: "Free",
            HELD: "Held",
            OCCUPIED: "Occupied",
            RESERVED: "Reserved",
            DEPARTURE_REQUESTED: "Departing",
            CLEANING: "Cleaning"
        };
        return map[status] || status || "Free";
    }

    function renderCheckoutHoldBar() {
        var $bar = $("#bbCoTableHoldBar");
        if (!$bar.length) { return; }
        if (checkoutServiceType !== "DINE_IN") {
            $bar.hide();
            return;
        }
        $bar.show();

        // Check if activeDiningSession is ACTIVE or DEPARTURE_REQUESTED (e.g. QR+PIN or seated)
        if (activeDiningSession && (activeDiningSession.status === "ACTIVE" || activeDiningSession.status === "DEPARTURE_REQUESTED")) {
            $bar.html(
                '<div class="bb_hold_active_row">' +
                '  <div>' +
                '    <strong>' + esc(activeDiningSession.table_label) + ' &middot; Active Session</strong>' +
                '    <div class="text-muted" style="font-size:12px;">Session <code>' + esc(activeDiningSession.session_code) + '</code> &middot; Orders attach directly to your table.</div>' +
                '  </div>' +
                '  <span class="status_badge status_ready">Table Verified</span>' +
                '</div>'
            );
            return;
        }

        // Check if activeDiningSession is HOLD
        if (activeDiningSession && activeDiningSession.status === "HOLD") {
            var expMs = activeDiningSession.hold_expires_at ? Date.parse(activeDiningSession.hold_expires_at) : 0;
            var remSec = Math.max(0, Math.floor((expMs - Date.now()) / 1000));
            if (remSec <= 0) {
                activeDiningSession = null;
                $bar.html(
                    '<div class="bb_hold_warn">' +
                    '  <strong>5-minute hold expired.</strong> Please select an available table and confirm again.' +
                    '</div>'
                );
                fetchFloorAvailability(checkoutGuestCount).then(renderCheckoutFloorGrid);
                return;
            }
            var mm = Math.floor(remSec / 60);
            var ss = remSec % 60;
            var timerTxt = (mm < 10 ? "0" : "") + mm + ":" + (ss < 10 ? "0" : "") + ss;
            var pinTxt = activeDiningSession.dining_pin ? ' &middot; Dining PIN: <code>' + esc(activeDiningSession.dining_pin) + '</code>' : '';
            $bar.html(
                '<div class="bb_hold_active_row">' +
                '  <div>' +
                '    <strong>' + esc(activeDiningSession.table_label) + ' &middot; Held for You</strong>' +
                '    <div class="text-muted" style="font-size:12px;">Hold expires in <strong id="bbCoHoldCountdown">' + timerTxt + '</strong>' + pinTxt + '</div>' +
                '  </div>' +
                '  <button type="button" class="bb_btn_secondary btn-sm" id="bbReleaseTableHoldBtn">Change Table</button>' +
                '</div>'
            );
            return;
        }

        var tables = floorAvailability.tables || [];
        var chosen = null;
        for (var i = 0; i < tables.length; i++) {
            if (Number(tables[i].id) === Number(checkoutSelectedTableId)) {
                chosen = tables[i];
                break;
            }
        }
        if (!chosen) {
            $bar.html(
                '<div class="text-muted" style="font-size:12.5px;">Select any highlighted free table above (recommended smallest fit for ' +
                esc(checkoutGuestCount) + (Number(checkoutGuestCount) === 1 ? ' guest' : ' guests') + '), then confirm your 5-minute hold.</div>'
            );
            return;
        }
        $bar.html(
            '<div class="bb_hold_active_row">' +
            '  <div>' +
            '    <strong>' + esc(chosen.table_label) + ' &middot; ' + esc(chosen.capacity) + ' ' + (chosen.capacity === 1 ? 'seat' : 'seats') + '</strong>' +
            '    <div class="text-muted" style="font-size:12px;">A 5-minute reservation hold begins when you confirm your table.</div>' +
            '  </div>' +
            '  <button type="button" class="bb_btn_primary btn-sm" id="bbConfirmTableHoldBtn">Confirm Table &amp; Continue</button>' +
            '</div>'
        );
    }

    function renderCheckoutFloorGrid() {
        var $grid = $("#bbCoFloorGrid");
        var $wl = $("#bbCoWaitlistBox");
        if (!$grid.length) { return; }

        var tables = floorAvailability.tables || [];
        var recId = floorAvailability.recommended_table_id;
        var hasSelectableForParty = false;

        // Auto-pick recommended table if nothing chosen yet and no active session
        if (!activeDiningSession && !checkoutSelectedTableId && recId) {
            checkoutSelectedTableId = recId;
        }

        var cardsHtml = tables.map(function (t) {
            var isOwnSessionTable = activeDiningSession && Number(activeDiningSession.table_id) === Number(t.id);
            var canSelect = Boolean(t.is_selectable) || isOwnSessionTable;
            if (t.is_selectable && Number(t.capacity) >= Number(checkoutGuestCount)) {
                hasSelectableForParty = true;
            }
            var isSelected = isOwnSessionTable || (Number(checkoutSelectedTableId) === Number(t.id) && canSelect);
            var isRec = !activeDiningSession && recId && Number(recId) === Number(t.id) && t.is_selectable;
            var statusLbl = isOwnSessionTable ? "Yours" : floorStatusBadgeLabel(t.floor_status);
            var cls = "bb_co_tbl_btn";
            if (isSelected) { cls += " is-selected"; }
            if (isRec) { cls += " is-recommended"; }
            if (!canSelect) { cls += " is-disabled"; }
            var shortName = "T" + String(t.table_label || t.id).replace(/\D+/g, "");
            return '' +
                '<button type="button" class="' + cls + '" data-co-table-id="' + esc(t.id) + '" ' +
                (canSelect ? '' : 'disabled aria-disabled="true"') +
                ' title="' + esc(t.table_label + " · " + t.capacity + " seats · " + statusLbl) + '">' +
                '  <div class="bb_co_tbl_top">' +
                '    <span class="bb_co_tbl_code">' + esc(shortName) + '</span>' +
                (isRec ? '<span class="bb_co_rec_dot" title="Recommended">Best</span>' : '') +
                '  </div>' +
                '  <div class="bb_co_tbl_cap">' + esc(t.capacity) + (t.capacity === 1 ? ' seat' : ' seats') + '</div>' +
                '  <div class="bb_co_tbl_st">' + esc(statusLbl) + '</div>' +
                '</button>';
        }).join("");

        $grid.html(cardsHtml || '<div class="text-muted" style="font-size:12px;">Loading tables...</div>');

        if ($wl.length) {
            if (!activeDiningSession && !hasSelectableForParty && tables.length) {
                var activeWait = (customerWaitlist || []).find(function (w) { return w.status === "WAITING" || w.status === "NOTIFIED"; });
                if (activeWait) {
                    $wl.show().html(
                        '<div class="d-flex justify-content-between align-items-center flex-wrap" style="gap:8px;">' +
                        '  <div><strong>On Waiting List</strong> &middot; Party of ' + esc(activeWait.guest_count) + ' (' + esc(activeWait.status) + ')</div>' +
                        '  <button type="button" class="bb_btn_secondary btn-sm" data-cancel-waitlist="' + esc(activeWait.id) + '">Leave Waitlist</button>' +
                        '</div>'
                    );
                } else {
                    $wl.show().html(
                        '<div class="d-flex justify-content-between align-items-center flex-wrap" style="gap:8px;">' +
                        '  <div><strong>No free ' + esc(checkoutGuestCount) + '+ seat table right now.</strong> Join the waiting list or pick Counter Pickup.</div>' +
                        '  <button type="button" class="bb_btn_secondary btn-sm" id="bbCoJoinWaitlistBtn">Join Waiting List</button>' +
                        '</div>'
                    );
                }
            } else {
                $wl.hide();
            }
        }

        // Sync hidden #coTable for legacy compatibility
        if ($("#coTable").length) {
            if (checkoutServiceType === "COUNTER_PICKUP") {
                $("#coTable").val("COUNTER_PICKUP");
            } else if (activeDiningSession && activeDiningSession.table_id) {
                $("#coTable").val(String(activeDiningSession.table_id));
            } else if (checkoutSelectedTableId) {
                $("#coTable").val(String(checkoutSelectedTableId));
            }
        }

        renderCheckoutHoldBar();
    }

    function fetchCart() {
        if (!currentUser) {
            currentCart = { items: [], item_count: 0, subtotal_amount: "0.00" };
            updateCartBadge();
            return Promise.resolve(currentCart);
        }
        return fetch("/api/v1/cart/", { credentials: "same-origin" })
            .then(function (res) {
                if (!res.ok) { return currentCart; }
                return res.json();
            })
            .then(function (data) {
                currentCart = data || currentCart;
                updateCartBadge();
                return currentCart;
            })
            .catch(function () {
                updateCartBadge();
                return currentCart;
            });
    }

    function formatTime12h(mins) {
        var h24 = Math.floor(mins / 60);
        var m = mins % 60;
        var ampm = h24 >= 12 ? "PM" : "AM";
        var h12 = h24 % 12 || 12;
        return h12 + ":" + (m < 10 ? "0" : "") + m + " " + ampm;
    }

    function formatTime24h(mins) {
        var h = Math.floor(mins / 60);
        var m = mins % 60;
        return (h < 10 ? "0" : "") + h + ":" + (m < 10 ? "0" : "") + m;
    }

    function findPackageByName(name) {
        for (var i = 0; i < eventPackages.length; i++) {
            if (eventPackages[i].name === name) {
                return eventPackages[i];
            }
        }
        return null;
    }

    function syncBookingOptionsForPackage() {
        var $pkgSel = $("#bookPackage");
        var $timeSel = $("#bookTime");
        var $guestSel = $("#bookGuests");
        if (!$pkgSel.length || !$timeSel.length || !$guestSel.length) { return; }

        var pkg = findPackageByName($pkgSel.val()) || (eventPackages && eventPackages[0]) || null;
        var duration = pkg ? Number(pkg.default_duration_minutes || 60) : 60;
        var maxGuests = pkg ? Number(pkg.max_guests || 4) : 4;

        // Opening hours: 08:00 (480m) to 22:30 (1350m) IST
        var openMins = 8 * 60;
        var closeMins = 22 * 60 + 30;
        var lastStart = closeMins - duration;
        var prevTime = $timeSel.val();
        var timeOpts = '<option value="" disabled' + (prevTime ? '' : ' selected') + '>Select time</option>';
        for (var t = openMins; t <= lastStart; t += 60) {
            var val24 = formatTime24h(t);
            timeOpts += '<option value="' + val24 + '"' + (prevTime === val24 ? ' selected' : '') + '>' + formatTime12h(t) + '</option>';
        }
        $timeSel.html(timeOpts);

        var prevGuest = Number($guestSel.val() || 0);
        var guestCounts = [];
        for (var g = 1; g <= Math.min(4, maxGuests); g++) { guestCounts.push(g); }
        if (maxGuests > 4) {
            [8, 12, 16, 20, 24, 30, 36, 40].forEach(function (n) {
                if (n <= maxGuests && guestCounts.indexOf(n) === -1) { guestCounts.push(n); }
            });
            if (guestCounts.indexOf(maxGuests) === -1) { guestCounts.push(maxGuests); }
        }
        var guestOpts = '<option value="" disabled' + (prevGuest && prevGuest <= maxGuests ? '' : ' selected') + '>Select</option>';
        guestCounts.forEach(function (cnt) {
            var label = cnt === 1 ? "1 Guest (Solo)" : (cnt + " Guests" + (pkg && pkg.is_full_lounge && cnt > 4 ? " (Full Lounge)" : ""));
            guestOpts += '<option value="' + cnt + '"' + (prevGuest === cnt ? ' selected' : '') + '>' + label + '</option>';
        });
        $guestSel.html(guestOpts);

        if (typeof $.fn.niceSelect === "function") {
            $timeSel.niceSelect("update");
            $guestSel.niceSelect("update");
        }
    }

    function renderBookingPackagesAndOptions() {
        var $grid = $("#bookPackagesGrid");
        var $pkgSel = $("#bookPackage");
        if ($pkgSel.length && eventPackages.length) {
            var cur = $pkgSel.val();
            $pkgSel.html(eventPackages.map(function (pkg) {
                return '<option value="' + esc(pkg.name) + '"' + (cur === pkg.name ? ' selected' : '') + '>' + esc(pkg.name) + '</option>';
            }).join(""));
            if (typeof $.fn.niceSelect === "function") { $pkgSel.niceSelect("update"); }
        }
        if ($grid.length) {
            if (!eventPackages.length) {
                $grid.html('<div class="text-muted py-3">Unable to load event packages right now. Please refresh.</div>');
            } else {
                $grid.html(eventPackages.map(function (pkg) {
                    var priceNum = Number(pkg.price || 0);
                    var priceText = priceNum <= 0 ? "&#8377;0" : formatINR(priceNum);
                    var capLabel = pkg.is_full_lounge
                        ? ("Private 16-table cafe up to " + pkg.max_guests + " guests")
                        : ("Up to " + pkg.max_guests + " guests");
                    return '' +
                        '<div class="package_card">' +
                        '  <h5>' + esc(pkg.name) + '</h5>' +
                        '  <div class="package_price">' + priceText + ' <span>' + esc(pkg.default_duration_minutes) + ' mins</span></div>' +
                        '  <ul>' +
                        '    <li><i class="fa fa-check" aria-hidden="true"></i> ' + esc(capLabel) + '</li>' +
                        '    <li><i class="fa fa-check" aria-hidden="true"></i> ' + esc(pkg.description || "In-cafe reservation package") + '</li>' +
                        '  </ul>' +
                        '  <button type="button" class="bb_btn_primary w-100" data-select-package="' + esc(pkg.name) + '">Select Package</button>' +
                        '</div>';
                }).join(""));
            }
        }
        syncBookingOptionsForPackage();
    }

    function fetchEventPackages() {
        return apiRequest("GET", "/api/v1/event-packages/")
            .then(function (data) {
                eventPackages = data || [];
                renderBookingPackagesAndOptions();
                return eventPackages;
            })
            .catch(function () {
                eventPackages = [];
                renderBookingPackagesAndOptions();
                return [];
            });
    }

    function fetchCustomerBookings() {
        if (!currentUser) {
            customerReservations = [];
            customerEvents = [];
            return Promise.resolve();
        }
        return Promise.all([
            apiRequest("GET", "/api/v1/reservations/").catch(function () { return []; }),
            apiRequest("GET", "/api/v1/events/").catch(function () { return []; })
        ]).then(function (results) {
            customerReservations = results[0] || [];
            customerEvents = results[1] || [];
        });
    }

    var prevCustomerUnread = null;
    var sharedAudioCtx = null;

    function unlockNotificationAudio() {
        try {
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) { return; }
            if (!sharedAudioCtx) {
                sharedAudioCtx = new AudioCtx();
            }
            if (sharedAudioCtx.state === "suspended") {
                sharedAudioCtx.resume().catch(function () {});
            }
        } catch (e) {}
    }
    $(document).one("click keydown touchstart", unlockNotificationAudio);

    function playNotificationChime() {
        try {
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) { return; }
            var ctx = sharedAudioCtx || new AudioCtx();
            sharedAudioCtx = ctx;
            if (ctx.state === "suspended") {
                ctx.resume().catch(function () {});
            }
            var now = ctx.currentTime;
            var osc = ctx.createOscillator();
            var gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.setValueAtTime(880, now);
            osc.frequency.setValueAtTime(1046.5, now + 0.09);
            gain.gain.setValueAtTime(0.06, now);
            gain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start(now);
            osc.stop(now + 0.29);
        } catch (e) {}
    }

    function updateCustomerNotifBadge() {
        var count = Number(customerUnreadCount || 0);
        $("#navNotifBadge").text(count).attr("data-count", count);
    }

    function fetchCustomerNotifications() {
        if (!currentUser) {
            customerNotifications = [];
            customerUnreadCount = 0;
            prevCustomerUnread = null;
            updateCustomerNotifBadge();
            return Promise.resolve();
        }
        return apiRequest("GET", "/api/v1/notifications/")
            .then(function (data) {
                customerNotifications = (data && data.results) || [];
                customerUnreadCount = Number((data && data.unread_count) || 0);
                if (prevCustomerUnread !== null && customerUnreadCount > prevCustomerUnread) {
                    playNotificationChime();
                }
                prevCustomerUnread = customerUnreadCount;
                updateCustomerNotifBadge();
            })
            .catch(function () {
                customerNotifications = [];
                customerUnreadCount = 0;
                updateCustomerNotifBadge();
            });
    }

    function fetchPublicFeedback() {
        return apiRequest("GET", "/api/v1/feedback/public/")
            .then(function (data) { publicFeedback = data || []; return publicFeedback; })
            .catch(function () { publicFeedback = []; return []; });
    }

    function fetchCustomerFeedbackData() {
        if (!currentUser) {
            customerFeedback = [];
            eligibleFeedbackOrders = [];
            return Promise.resolve();
        }
        return Promise.all([
            apiRequest("GET", "/api/v1/feedback/").catch(function () { return []; }),
            apiRequest("GET", "/api/v1/feedback/eligible-orders/").catch(function () { return []; })
        ]).then(function (results) {
            customerFeedback = results[0] || [];
            eligibleFeedbackOrders = results[1] || [];
        });
    }

    function fetchCustomerOrders() {
        if (!currentUser) {
            customerOrders = [];
            return Promise.resolve([]);
        }
        return fetch("/api/v1/orders/", { credentials: "same-origin" })
            .then(function (res) { return res.ok ? res.json() : []; })
            .then(function (data) { customerOrders = data || []; return customerOrders; })
            .catch(function () { customerOrders = []; return []; });
    }

    function esc(str) {
        return $("<div>").text(str == null ? "" : String(str)).html();
    }

    function formatINR(num) {
        return "\u20B9" + Number(num || 0).toLocaleString("en-IN");
    }

    function todayISO() {
        var d = new Date();
        return d.toISOString().slice(0, 10);
    }

    function genId(prefix) {
        return prefix + "-" + Math.floor(1000 + Math.random() * 9000);
    }

    function statusClass(status) {
        var s = String(status || "").toLowerCase();
        if (s.indexOf("confirm") >= 0 || s.indexOf("ready") >= 0 || s.indexOf("complete") >= 0 || s.indexOf("paid") >= 0) {
            return "is-confirmed";
        }
        if (s.indexOf("prepar") >= 0) {
            return "is-preparing";
        }
        if (s.indexOf("cancel") >= 0) {
            return "is-cancelled";
        }
        return "";
    }

    var toastTimer = null;
    var lastToastMsg = "";
    function showToast(msg) {
        var cleanMsg = $.trim(String(msg || ""));
        if (!cleanMsg) { return; }
        var $toast = $(".demo_toast");
        if (!$toast.length) {
            $toast = $('<div class="demo_toast" role="status" aria-live="polite" aria-atomic="true"></div>').appendTo("body");
        }
        if ($toast.hasClass("is-visible") && lastToastMsg === cleanMsg) {
            clearTimeout(toastTimer);
            toastTimer = setTimeout(function () {
                $toast.removeClass("is-visible");
            }, 3000);
            return;
        }
        lastToastMsg = cleanMsg;
        $toast.removeClass("is-visible");
        void $toast[0].offsetWidth;
        $toast.html('<span class="bb_toast_msg"></span>').find(".bb_toast_msg").text(cleanMsg);
        $toast.addClass("is-visible");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () {
            $toast.removeClass("is-visible");
        }, 3000);
    }

    function updateAuthNavbarState() {
        var $accBtns = $(".js-open-account");
        if (currentUser) {
            var label = "Signed in as " + (currentUser.full_name || currentUser.email || "Customer");
            $accBtns.addClass("is-authenticated").attr("title", label).attr("aria-label", label);
        } else {
            $accBtns.removeClass("is-authenticated").attr("title", "My Account").attr("aria-label", "Customer account and profile");
        }
    }

    function completeCustomerAuth(user, welcomeMsg) {
        currentUser = user;
        updateAuthNavbarState();
        closeOverlays();
        showToast(welcomeMsg);

        Promise.all([
            fetchCustomerNotifications(),
            fetchCart(),
            fetchCustomerOrders(),
            fetchCustomerBookings(),
            fetchCustomerFeedbackData(),
            fetchMyTable()
        ]).then(function () {
            renderSavedBookings();
            var action = pendingAuthAction;
            pendingAuthAction = null;
            if (!action) { return; }
            if (action.type === "add_to_cart") {
                addToCart(action.menuItemId, action.name, action.price);
            } else if (action.type === "buy_now") {
                directCheckoutItem = {
                    menu_item_id: Number(action.menuItemId),
                    name: action.name,
                    unit_price: Number(action.price || 0),
                    quantity: 1
                };
                if (typeof resumeCheckoutModal === "function") {
                    resumeCheckoutModal();
                }
            } else if (action.type === "booking") {
                var $bf = $(".booking_form");
                if ($bf.length) { $bf.trigger("submit"); }
            } else if (action.type === "session_join" && action.sessionQr) {
                performSessionQrJoin(action.sessionQr);
            } else if (action.type === "qr_join" && action.qrToken) {
                pendingQrToken = action.qrToken;
                $("#bbQrPinInput").val("");
                $("#bbQrJoinFeedback").removeClass("is-success is-error").text("");
                openOverlay("#bbQrJoinOverlay");
            }
        });
    }

    // Inject shared Cart Drawer, Checkout Modal, and Account Modal once
    function injectSharedModals() {
        if ($("#bbCartOverlay").length) {
            return;
        }

        var markup = '' +
            /* Cart Drawer */
            '<div class="bb_overlay bb_overlay--drawer" id="bbCartOverlay" role="dialog" aria-modal="true" aria-labelledby="bbCartTitle">' +
            '  <div class="bb_dialog">' +
            '    <div class="bb_dialog_header">' +
            '      <h3 id="bbCartTitle">Your Cart</h3>' +
            '      <button type="button" class="bb_close_btn" data-bb-close aria-label="Close cart">&times;</button>' +
            '    </div>' +
            '    <div class="bb_drawer_body" id="bbCartItems"></div>' +
            '    <div class="bb_drawer_footer">' +
            '      <div class="cart_total_row"><span>Total</span><span id="bbCartTotal">\u20B90</span></div>' +
            '      <div class="d-flex flex-column" style="gap:8px;">' +
            '        <button type="button" class="bb_btn_primary" id="bbOpenCheckoutBtn">Proceed to Checkout</button>' +
            '        <button type="button" class="bb_btn_secondary" id="bbClearCartBtn">Clear Cart</button>' +
            '      </div>' +
            '    </div>' +
            '  </div>' +
            '</div>' +

            /* Checkout & Payment Modal (PDF Order + Payment Tables — In-Cafe Only) */
            '<div class="bb_overlay" id="bbCheckoutOverlay" role="dialog" aria-modal="true" aria-labelledby="bbCheckoutTitle">' +
            '  <div class="bb_dialog">' +
            '    <div class="bb_dialog_header">' +
            '      <h3 id="bbCheckoutTitle">In-Cafe Checkout &amp; Payment</h3>' +
            '      <button type="button" class="bb_close_btn" data-bb-close aria-label="Close checkout">&times;</button>' +
            '    </div>' +
            '    <div id="bbCheckoutSummary" class="bb_record_card"></div>' +
            '    <div class="bb_record_card" id="bbCheckoutCouponBox">' +
            '      <label for="coCouponInput" class="font-weight-bold mb-1" style="font-size:13px;">Promo Coupon (Optional · 1 per order)</label>' +
            '      <div class="d-flex" style="gap:8px;">' +
            '        <input id="coCouponInput" type="text" class="form-control" placeholder="Enter coupon code" style="text-transform:uppercase;">' +
            '        <button type="button" class="bb_btn_primary btn-sm" id="coApplyCouponBtn" style="white-space:nowrap;">Apply</button>' +
            '        <button type="button" class="bb_btn_secondary btn-sm" id="coRemoveCouponBtn" style="display:none;white-space:nowrap;">Remove</button>' +
            '      </div>' +
            '      <div id="coCouponFeedback" class="booking_feedback mt-1" role="status" aria-live="polite"></div>' +
            '      <div id="bbEligibleCouponsList" class="bb_coupon_chips"></div>' +
            '    </div>' +
            '    <p class="mb-3 text-muted" style="font-size:13.5px;"><strong>Dine-in &amp; counter pickup only.</strong> Home delivery is not offered.</p>' +
            '    <form id="bbCheckoutForm" novalidate>' +
            '      <div class="form-group">' +
            '        <label for="coName">Customer Name</label>' +
            '        <input id="coName" type="text" class="form-control" required placeholder="Your full name">' +
            '      </div>' +
            '      <div class="form-group">' +
            '        <label for="coPhone">Phone Number</label>' +
            '        <input id="coPhone" type="tel" class="form-control" required placeholder="e.g. 9876543210">' +
            '      </div>' +
            '      <div class="form-group">' +
            '        <label class="d-block mb-1">Service Type &amp; Table Selection</label>' +
            '        <div class="bb_co_service_tabs" role="group" aria-label="Service type">' +
            '          <button type="button" class="bb_co_svc_btn is-active" data-co-service="DINE_IN">Dine-In (Select Table)</button>' +
            '          <button type="button" class="bb_co_svc_btn" data-co-service="COUNTER_PICKUP">Counter Pickup</button>' +
            '        </div>' +
            '        <select id="coTable" class="d-none" aria-hidden="true">' +
            '          <option value="COUNTER_PICKUP">Counter Pickup</option>' +
            '        </select>' +
            '        <div id="bbCoTableSection" class="bb_co_table_section mt-2">' +
            '          <div class="d-flex justify-content-between align-items-center flex-wrap mb-2" style="gap:8px;">' +
            '            <span style="font-size:12.5px;font-weight:600;">Party Size:</span>' +
            '            <div class="bb_co_guest_pills" role="group" aria-label="Party size">' +
            '              <button type="button" class="bb_co_guest_btn" data-co-guests="1">1 Guest</button>' +
            '              <button type="button" class="bb_co_guest_btn is-active" data-co-guests="2">2 Guests</button>' +
            '              <button type="button" class="bb_co_guest_btn" data-co-guests="4">3&ndash;4 Guests</button>' +
            '            </div>' +
            '          </div>' +
            '          <div id="bbCoFloorGrid" class="bb_co_floor_grid" aria-label="16 café tables"></div>' +
            '          <div id="bbCoTableHoldBar" class="bb_co_hold_bar mt-2"></div>' +
            '          <div id="bbCoWaitlistBox" class="bb_co_waitlist_box mt-2" style="display:none;"></div>' +
            '        </div>' +
            '      </div>' +
            '      <div class="form-group">' +
            '        <label for="coMethod">Payment Method</label>' +
            '        <select id="coMethod" class="form-control">' +
            '          <option value="UPI">UPI (GPay, PhonePe, Paytm, BHIM)</option>' +
            '          <option value="Card">Debit / Credit Card</option>' +
            '          <option value="Net Banking">Net Banking</option>' +
            '          <option value="Cash at Counter">Cash at Counter</option>' +
            '        </select>' +
            '      </div>' +

            /* Razorpay Test Mode & Cash Payment Info Panels */
            '      <div class="payment_method_panel is-active" id="payPanelUPI">' +
            '        <div class="upi_qr_box">' +
            '          <i class="fa fa-bolt" aria-hidden="true"></i>' +
            '          <div><strong>Razorpay UPI (Test Mode)</strong><br>Scan QR or enter a test UPI ID inside the secure Razorpay Checkout popup. No real money is charged.</div>' +
            '        </div>' +
            '      </div>' +

            '      <div class="payment_method_panel" id="payPanelCard">' +
            '        <div class="upi_qr_box">' +
            '          <i class="fa fa-credit-card" aria-hidden="true"></i>' +
            '          <div><strong>Razorpay Card Checkout (Test Mode)</strong><br>Enter Razorpay test card details inside the secure Razorpay popup. Card numbers are never handled or stored by the cafe server.</div>' +
            '        </div>' +
            '      </div>' +

            '      <div class="payment_method_panel" id="payPanelNetBanking">' +
            '        <div class="upi_qr_box">' +
            '          <i class="fa fa-university" aria-hidden="true"></i>' +
            '          <div><strong>Razorpay Net Banking (Test Mode)</strong><br>Select your test bank inside the secure Razorpay Checkout popup to simulate an instant transfer.</div>' +
            '        </div>' +
            '      </div>' +

            '      <div class="payment_method_panel" id="payPanelCash">' +
            '        <p class="mb-2" style="font-size:13.5px;">Pay <strong id="coCashAmount">\u20B90</strong> at the cafe counter when your order is called.</p>' +
            '        <div class="form-group mb-0">' +
            '          <label for="coCashChange">Change Needed For (optional)</label>' +
            '          <select id="coCashChange" class="form-control">' +
            '            <option value="Exact Amount">Exact Amount</option>' +
            '            <option value="\u20B9500 Note">\u20B9500 Note</option>' +
            '            <option value="\u20B92000 Note">\u20B92000 Note</option>' +
            '          </select>' +
            '        </div>' +
            '      </div>' +

            '      <button type="submit" class="bb_btn_primary w-100" id="bbPaySubmitBtn">Pay with Razorpay</button>' +
            '      <p class="mt-2 mb-0 text-muted" style="font-size:12.5px;">Razorpay Test Mode active for online payments. Cash orders remain pending until confirmed at the counter.</p>' +
            '      <div id="bbCheckoutFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
            '    </form>' +
            '  </div>' +
            '</div>' +

            /* Account Modal (Profile, Login, Sign Up, Forgot Password, Change Password) */
            '<div class="bb_overlay" id="bbAccountOverlay" role="dialog" aria-modal="true" aria-labelledby="bbAccountTitle">' +
            '  <div class="bb_dialog">' +
            '    <div class="bb_dialog_header">' +
            '      <h3 id="bbAccountTitle">My Account</h3>' +
            '      <button type="button" class="bb_close_btn" data-bb-close aria-label="Close account">&times;</button>' +
            '    </div>' +
            '    <div id="bbAccountBody"></div>' +
            '  </div>' +
            '</div>' +

            /* Order Placed Successfully Celebration Modal */
            '<div class="bb_overlay" id="bbOrderSuccessOverlay" role="dialog" aria-modal="true" aria-labelledby="bbOrderSuccessTitle">' +
            '  <div class="bb_dialog bb_success_dialog">' +
            '    <div class="bb_success_icon_wrap" aria-hidden="true">' +
            '      <svg viewBox="0 0 36 36"><path d="M8 18.5 L15 25.5 L28 11.5" /></svg>' +
            '    </div>' +
            '    <h3 id="bbOrderSuccessTitle" class="bb_success_title">Order Placed Successfully!</h3>' +
            '    <p id="bbOrderSuccessSub" class="bb_success_sub"></p>' +
            '    <div id="bbOrderSuccessBadge" class="bb_success_badge"></div>' +
            '    <div id="bbOrderSuccessMeta" class="bb_success_meta"></div>' +
            '    <div class="bb_success_actions">' +
            '      <button type="button" class="bb_btn_primary" id="bbSuccessTrackBtn">Track Order</button>' +
            '      <button type="button" class="bb_btn_secondary" data-bb-close>Continue Browsing</button>' +
            '    </div>' +
            '  </div>' +
            '</div>' +

            /* Right-Side Sliding My Activity Drawer (My Orders & My Bookings) */
            '<div class="bb_overlay bb_overlay--drawer" id="bbActivityOverlay" role="dialog" aria-modal="true" aria-labelledby="bbActivityTitle">' +
            '  <div class="bb_dialog">' +
            '    <div class="bb_dialog_header">' +
            '      <h3 id="bbActivityTitle">My Activity</h3>' +
            '      <button type="button" class="bb_close_btn" data-bb-close aria-label="Close activity">&times;</button>' +
            '    </div>' +
            '    <div class="bb_drawer_body" id="bbActivityBody"></div>' +
            '  </div>' +
            '</div>' +

            /* Right-Side Sliding Notifications Drawer */
            '<div class="bb_overlay bb_overlay--drawer" id="bbNotificationsOverlay" role="dialog" aria-modal="true" aria-labelledby="bbNotificationsTitle">' +
            '  <div class="bb_dialog">' +
            '    <div class="bb_dialog_header">' +
            '      <h3 id="bbNotificationsTitle">Notifications</h3>' +
            '      <button type="button" class="bb_close_btn" data-bb-close aria-label="Close notifications">&times;</button>' +
            '    </div>' +
            '    <div class="bb_drawer_body" id="bbNotificationsBody"></div>' +
            '  </div>' +
            '</div>' +

            /* Table QR & Dining PIN Verification Modal */
            '<div class="bb_overlay" id="bbQrJoinOverlay" role="dialog" aria-modal="true" aria-labelledby="bbQrJoinTitle">' +
            '  <div class="bb_dialog" style="max-width:440px;">' +
            '    <div class="bb_dialog_header">' +
            '      <h3 id="bbQrJoinTitle">Table QR Check-In</h3>' +
            '      <button type="button" class="bb_close_btn" data-bb-close aria-label="Close table check-in">&times;</button>' +
            '    </div>' +
            '    <p class="text-muted mb-3" style="font-size:13.5px;">Enter the 6-digit Dining PIN shown on your table or provided by Bloom &amp; Bite staff to link your orders to this table.</p>' +
            '    <form id="bbQrJoinForm" novalidate>' +
            '      <div class="form-group">' +
            '        <label for="bbQrPinInput">6-Digit Dining PIN</label>' +
            '        <input id="bbQrPinInput" type="text" inputmode="numeric" maxlength="6" class="form-control text-center" placeholder="e.g. 482910" style="letter-spacing:0.25em;font-size:20px;font-weight:700;" required>' +
            '      </div>' +
            '      <button type="submit" class="bb_btn_primary w-100" id="bbQrJoinSubmitBtn">Verify Table PIN</button>' +
            '      <div id="bbQrJoinFeedback" class="booking_feedback mt-2" role="status" aria-live="polite"></div>' +
            '    </form>' +
            '  </div>' +
            '</div>';

        $("body").append(markup);
    }

    function openOverlay(selector) {
        $(".bb_overlay").removeClass("is-open");
        $(selector).addClass("is-open");
        $("body").css("overflow", "hidden");
    }

    function closeOverlays() {
        var wasCheckoutOpen = $("#bbCheckoutOverlay").hasClass("is-open");
        stopCheckoutTimers();
        if (myTableElapsedTimer) {
            clearInterval(myTableElapsedTimer);
            myTableElapsedTimer = null;
        }
        if (wasCheckoutOpen && activeDiningSession && activeDiningSession.status === "HOLD" && !checkoutOrderCreatedForHold) {
            var releaseId = activeDiningSession.id;
            activeDiningSession = null;
            apiRequest("POST", "/api/v1/floor/hold/release/", { dining_session_id: releaseId }).catch(function () {});
        }
        $(".bb_overlay").removeClass("is-open");
        $("body").css("overflow", "");
    }

    function showOrderSuccessModal(opts) {
        var o = opts || {};
        $("#bbOrderSuccessSub").text(o.subtitle || "Your in-cafe order has been confirmed.");
        $("#bbOrderSuccessBadge").text((o.orderNumber || "Order") + (o.statusLabel ? " · " + o.statusLabel : ""));
        var metaLines = [];
        if (o.tableLabel) {
            metaLines.push("<div><strong>Service:</strong> " + esc(o.tableLabel) + "</div>");
        }
        if (o.totalLabel) {
            metaLines.push("<div><strong>Total:</strong> " + esc(o.totalLabel) + "</div>");
        }
        if (o.paymentLabel) {
            metaLines.push("<div><strong>Payment:</strong> " + esc(o.paymentLabel) + "</div>");
        }
        if (o.txnRef) {
            metaLines.push("<div><strong>Transaction Ref:</strong> " + esc(o.txnRef) + "</div>");
        }
        $("#bbOrderSuccessMeta").html(metaLines.join(""));
        openOverlay("#bbOrderSuccessOverlay");
        showToast("Order " + (o.orderNumber || "") + " placed successfully!");
    }

    // Cart rendering & badge update (backed by /api/v1/cart/)
    function updateCartBadge() {
        var count = Number((currentCart && currentCart.item_count) || 0);
        $(".cart-count").text(count).attr("data-count", count);
    }

    function renderCart() {
        var items = (currentCart && currentCart.items) || [];
        var $body = $("#bbCartItems");

        if (!currentUser) {
            $body.html('<p class="text-muted py-4 text-center">Sign in to your customer account to add items and place an in-cafe order.</p>');
            $("#bbCartTotal").text(formatINR(0));
            $("#bbOpenCheckoutBtn").prop("disabled", true);
            return;
        }

        if (!items.length) {
            $body.html('<p class="text-muted py-4 text-center">Your cart is empty. Add coffee, chai, snacks, or desserts from the menu.</p>');
            $("#bbCartTotal").text(formatINR(0));
            $("#bbOpenCheckoutBtn").prop("disabled", true);
            return;
        }

        $("#bbOpenCheckoutBtn").prop("disabled", false);
        var html = items.map(function (item) {
            return '' +
                '<div class="cart_item_row">' +
                '  <img src="' + esc(item.image_url || ((window.BB_STATIC_IMAGES_URL || "images/") + "coffee-cappuccino.jpg")) + '" alt="' + esc(item.name) + '">' +
                '  <div>' +
                '    <p class="cart_item_title">' + esc(item.name) + '</p>' +
                '    <p class="cart_item_price">' + formatINR(item.price) + ' each &nbsp;&middot;&nbsp; ' + formatINR(item.line_total) + '</p>' +
                '    <button type="button" class="qty_remove_btn" data-remove-id="' + item.id + '">Remove</button>' +
                '  </div>' +
                '  <div class="qty_controls">' +
                '    <button type="button" class="qty_btn" data-qty-id="' + item.id + '" data-qty-next="' + (item.quantity - 1) + '" aria-label="Decrease quantity">&minus;</button>' +
                '    <span>' + item.quantity + '</span>' +
                '    <button type="button" class="qty_btn" data-qty-id="' + item.id + '" data-qty-next="' + (item.quantity + 1) + '" aria-label="Increase quantity">+</button>' +
                '  </div>' +
                '</div>';
        }).join("");

        $body.html(html);
        $("#bbCartTotal").text(formatINR(currentCart.subtotal_amount || 0));
    }

    function addToCart(menuItemId, name, price, pendingType) {
        if (!currentUser) {
            pendingAuthAction = {
                type: pendingType || "add_to_cart",
                menuItemId: Number(menuItemId),
                name: name,
                price: price
            };
            activeAccountTab = "login";
            renderAccountModal();
            openOverlay("#bbAccountOverlay");
            showToast("Please sign in to continue.");
            return Promise.resolve(null);
        }
        return apiRequest("POST", "/api/v1/cart/items/", { menu_item_id: Number(menuItemId), quantity: 1 })
            .then(function (cartData) {
                currentCart = cartData;
                updateCartBadge();
                showToast("Added " + name + " (" + formatINR(price) + ") to cart.");
                return cartData;
            })
            .catch(function (err) {
                showToast(err.message);
                return null;
            });
    }

    // Account modal rendering (Profile, Login, Sign Up, Forgot Password, Reset Password)
    var activeAccountTab = "login";
    var pendingResetToken = "";
    var pendingRegDraft = null;
    var pendingResetEmail = "";
    var otpExpireLeft = 0;
    var otpResendLeft = 0;
    var otpCountdownTimer = null;

    function stopOtpTimer() {
        if (otpCountdownTimer) {
            window.clearInterval(otpCountdownTimer);
            otpCountdownTimer = null;
        }
    }

    function updateOtpTimerLabels() {
        var mins = Math.floor(otpExpireLeft / 60);
        var secs = otpExpireLeft % 60;
        var expText = otpExpireLeft > 0
            ? ("Expires in " + mins + ":" + (secs < 10 ? "0" : "") + secs)
            : "Code expired";
        $("#bbOtpExpireLabel, #bbResetOtpExpireLabel").text(expText);
        var $resendBtn = $("#bbOtpResendBtn, #bbResetOtpResendBtn");
        if ($resendBtn.length) {
            if (otpResendLeft > 0) {
                $resendBtn.prop("disabled", true).text("Resend in " + otpResendLeft + "s");
            } else {
                $resendBtn.prop("disabled", false).text("Resend Code");
            }
        }
    }

    function startOtpCountdown(expireSec, resendSec) {
        stopOtpTimer();
        otpExpireLeft = Number(expireSec || 300);
        otpResendLeft = Number(resendSec || 60);
        updateOtpTimerLabels();
        otpCountdownTimer = window.setInterval(function () {
            if (otpExpireLeft > 0) { otpExpireLeft -= 1; }
            if (otpResendLeft > 0) { otpResendLeft -= 1; }
            updateOtpTimerLabels();
            if (otpExpireLeft <= 0 && otpResendLeft <= 0) {
                stopOtpTimer();
            }
        }, 1000);
    }
    function pwdInputHtml(id, placeholder, autocompleteAttr, required) {
        return '' +
            '<div class="bb_pwd_wrap">' +
            '  <input id="' + id + '" type="password" class="form-control"' + (required ? ' required' : '') + ' autocomplete="' + autocompleteAttr + '" placeholder="' + placeholder + '">' +
            '  <button type="button" class="bb_pwd_toggle js-toggle-password" data-target="#' + id + '" aria-label="Show password"><i class="fa fa-eye" aria-hidden="true"></i></button>' +
            '</div>';
    }

    function renderAccountModal() {
        var $body = $("#bbAccountBody");
        var content = "";

        if (!currentUser && activeAccountTab === "login") {
            content = '' +
                '<form id="bbLoginForm" novalidate>' +
                '  <div class="form-group"><label for="loginEmail">Email</label><input id="loginEmail" type="email" class="form-control" required autocomplete="email" placeholder="you@example.com"><div class="bb_field_error" id="errLoginEmail"></div></div>' +
                '  <div class="form-group"><label for="loginPass">Password</label>' + pwdInputHtml("loginPass", "Enter password", "current-password", true) + '<div class="bb_field_error" id="errLoginPass"></div></div>' +
                '  <div class="d-flex justify-content-between align-items-center mb-3" style="font-size:13px;">' +
                '    <button type="button" class="btn btn-link p-0" style="color:#ffbe33;" data-acc-tab="forgot">Forgot password?</button>' +
                '    <button type="button" class="btn btn-link p-0" style="color:#d6cfc7;" data-acc-tab="register">Need an account? <strong style="color:#ffbe33;">Sign Up</strong></button>' +
                '  </div>' +
                '  <div id="bbAuthFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '  <button type="submit" class="bb_btn_primary w-100">Login</button>' +
                '</form>';
        } else if (!currentUser && activeAccountTab === "register") {
            var d = pendingRegDraft || {};
            content = '' +
                '<form id="bbRegisterForm" novalidate>' +
                '  <div class="form-group"><label for="regName">Full Name</label><input id="regName" type="text" class="form-control" required placeholder="Full name" value="' + esc(d.full_name || "") + '"><div class="bb_field_error" id="errRegName"></div></div>' +
                '  <div class="form-group"><label for="regEmail">Email</label><input id="regEmail" type="email" class="form-control" required autocomplete="email" placeholder="you@example.com" value="' + esc(d.email || "") + '"><div class="bb_field_error" id="errRegEmail"></div></div>' +
                '  <div class="form-group"><label for="regPhone">Phone Number</label><input id="regPhone" type="tel" class="form-control" required placeholder="9876543210" value="' + esc(d.phone_no || "") + '"><div class="bb_field_error" id="errRegPhone"></div></div>' +
                '  <div class="form-group"><label for="regAddr">City / Area <small class="text-muted">(Optional — Dine-in only)</small></label><input id="regAddr" type="text" class="form-control" placeholder="e.g. Ahmedabad" value="' + esc(d.address || "") + '"></div>' +
                '  <div class="form-group"><label for="regPass">Password</label>' + pwdInputHtml("regPass", "At least 8 characters", "new-password", true) + '<div class="bb_field_error" id="errRegPass"></div></div>' +
                '  <div id="bbAuthFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '  <button type="submit" class="bb_btn_primary w-100" id="bbRegSubmitBtn">Register Account</button>' +
                '  <div class="text-center mt-2" style="font-size:13px;">Already registered? <button type="button" class="btn btn-link p-0" style="color:#ffbe33;" data-acc-tab="login">Back to Login</button></div>' +
                '</form>';
        } else if (!currentUser && activeAccountTab === "register_otp") {
            var regEmail = (pendingRegDraft && pendingRegDraft.email) || "your email";
            var boxesHtml = [0, 1, 2, 3, 4, 5].map(function (idx) {
                return '<input type="text" inputmode="numeric" pattern="[0-9]" maxlength="1" class="bb_otp_digit" data-otp-idx="' + idx + '" aria-label="Verification digit ' + (idx + 1) + '"' + (idx === 0 ? ' autocomplete="one-time-code"' : '') + '>';
            }).join("");
            content = '' +
                '<form id="bbRegisterOtpForm" novalidate>' +
                '  <p class="mb-2" style="font-size:13.5px;color:#3d352e;">Enter the 6-digit verification code sent to <strong>' + esc(regEmail) + '</strong>.</p>' +
                '  <div class="bb_otp_grid">' + boxesHtml + '</div>' +
                '  <div class="bb_field_error mb-2" id="errRegOtp"></div>' +
                '  <div class="bb_otp_meta">' +
                '    <span id="bbOtpExpireLabel">Expires in 5:00</span>' +
                '    <div class="d-flex" style="gap:8px;">' +
                '      <button type="button" class="admin_action_btn" id="bbOtpResendBtn" disabled>Resend in 60s</button>' +
                '      <button type="button" class="admin_action_btn" id="bbOtpChangeEmailBtn">Change Email</button>' +
                '    </div>' +
                '  </div>' +
                '  <div id="bbAuthFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '  <button type="submit" class="bb_btn_primary w-100" id="bbOtpVerifyBtn">Verify &amp; Create Account</button>' +
                '</form>';
        } else if (!currentUser && activeAccountTab === "forgot") {
            content = '' +
                '<form id="bbForgotForm" novalidate>' +
                '  <p style="font-size:13.5px;color:#3d352e;">Enter your registered customer email to receive a 6-digit password reset code.</p>' +
                '  <div class="form-group"><label for="forgotEmail">Registered Email</label><input id="forgotEmail" type="email" class="form-control" required autocomplete="email" placeholder="you@example.com" value="' + esc(pendingResetEmail) + '"><div class="bb_field_error" id="errForgotEmail"></div></div>' +
                '  <div id="bbAuthFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '  <button type="submit" class="bb_btn_primary w-100" id="bbForgotSubmitBtn">Send Reset Code</button>' +
                '  <div class="text-center mt-2" style="font-size:13px;"><button type="button" class="btn btn-link p-0" style="color:#ffbe33;" data-acc-tab="login">Back to Login</button></div>' +
                '</form>';
        } else if (!currentUser && activeAccountTab === "reset_confirm") {
            var resetBoxesHtml = [0, 1, 2, 3, 4, 5].map(function (idx) {
                return '<input type="text" inputmode="numeric" pattern="[0-9]" maxlength="1" class="bb_otp_digit bb_reset_otp_digit" data-otp-idx="' + idx + '" aria-label="Reset code digit ' + (idx + 1) + '"' + (idx === 0 ? ' autocomplete="one-time-code"' : '') + '>';
            }).join("");
            content = '' +
                '<form id="bbResetConfirmForm" novalidate>' +
                '  <p class="mb-2" style="font-size:13.5px;color:#3d352e;">Enter the 6-digit code sent to <strong>' + esc(pendingResetEmail || "your email") + '</strong> and choose a new password.</p>' +
                '  <div class="bb_otp_grid">' + resetBoxesHtml + '</div>' +
                '  <div class="bb_field_error mb-2" id="errResetOtp"></div>' +
                '  <div class="bb_otp_meta">' +
                '    <span id="bbResetOtpExpireLabel">Expires in 5:00</span>' +
                '    <div class="d-flex" style="gap:8px;">' +
                '      <button type="button" class="admin_action_btn" id="bbResetOtpResendBtn" disabled>Resend in 60s</button>' +
                '      <button type="button" class="admin_action_btn" data-acc-tab="forgot">Change Email</button>' +
                '    </div>' +
                '  </div>' +
                '  <div class="form-group"><label for="resetNewPw">New Password</label>' + pwdInputHtml("resetNewPw", "At least 8 characters", "new-password", true) + '<div class="bb_field_error" id="errResetNewPw"></div></div>' +
                '  <div class="form-group"><label for="resetConfirmPw">Confirm New Password</label>' + pwdInputHtml("resetConfirmPw", "Repeat new password", "new-password", true) + '<div class="bb_field_error" id="errResetConfirmPw"></div></div>' +
                '  <div id="bbAuthFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '  <button type="submit" class="bb_btn_primary w-100" id="bbResetConfirmBtn">Reset Password</button>' +
                '  <div class="text-center mt-2" style="font-size:13px;"><button type="button" class="btn btn-link p-0" style="color:#ffbe33;" data-acc-tab="login">Back to Login</button></div>' +
                '</form>';
        } else if (currentUser) {
            var initials = (currentUser.full_name || currentUser.email || "U").trim().charAt(0).toUpperCase();
            content = '' +
                '<div class="bb_profile_hero">' +
                '  <div class="bb_profile_hero_left">' +
                '    <div class="bb_avatar_circle" aria-hidden="true">' + esc(initials) + '</div>' +
                '    <div class="bb_profile_meta">' +
                '      <div class="bb_profile_name">' + esc(currentUser.full_name || "Guest") + '</div>' +
                '      <div class="bb_profile_sub"><span>' + esc(currentUser.email) + '</span><span class="bb_code_pill">' + esc(currentUser.customer_code) + '</span><span class="bb_code_pill">In-Cafe Dine-In</span></div>' +
                '    </div>' +
                '  </div>' +
                '  <button type="button" class="bb_btn_secondary btn-sm" id="bbLogoutBtn">Sign Out</button>' +
                '</div>' +
                '<form id="bbProfileForm" class="bb_record_card" novalidate>' +
                '  <strong class="d-block mb-2">Dine-In Member Details</strong>' +
                '  <div class="form-group mb-2"><label for="profName">Full Name</label><input id="profName" type="text" class="form-control" required value="' + esc(currentUser.full_name) + '"></div>' +
                '  <div class="row">' +
                '    <div class="col-sm-6 form-group mb-2"><label for="profPhone">Phone Number (for table &amp; counter updates)</label><input id="profPhone" type="tel" class="form-control" required value="' + esc(currentUser.phone_no || "") + '"></div>' +
                '    <div class="col-sm-6 form-group mb-2"><label for="profAddr">City / Area <small class="text-muted">(Optional)</small></label><input id="profAddr" type="text" class="form-control" value="' + esc(currentUser.address || "") + '"></div>' +
                '  </div>' +
                '  <button type="submit" class="bb_btn_primary">Save Profile</button>' +
                '  <div id="bbProfileFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '</form>' +
                '<div class="bb_record_card mb-0">' +
                '  <div class="d-flex justify-content-between align-items-center">' +
                '    <strong>Password &amp; Security</strong>' +
                '    <button type="button" class="bb_btn_secondary btn-sm" id="bbTogglePwBtn" aria-expanded="false">Change Password</button>' +
                '  </div>' +
                '  <form id="bbPasswordForm" class="mt-3" style="display:none;" novalidate>' +
                '    <div class="form-group mb-2"><label for="pwCurrent">Current Password</label>' + pwdInputHtml("pwCurrent", "Current password", "current-password", true) + '</div>' +
                '    <div class="form-group mb-2"><label for="pwNew">New Password</label>' + pwdInputHtml("pwNew", "At least 8 characters", "new-password", true) + '</div>' +
                '    <button type="submit" class="bb_btn_primary">Update Password</button>' +
                '    <div id="bbPasswordFeedback" class="booking_feedback" role="status" aria-live="polite"></div>' +
                '  </form>' +
                '</div>';
        }

        $body.html(content);
    }

    function buildOrderTimelineHtml(ordStatus) {
        if (ordStatus === "CANCELLED") {
            return '' +
                '<div class="bb_order_timeline" aria-label="Order timeline">' +
                '  <div class="bb_tl_step is-done"><span class="bb_tl_dot"></span>Placed</div>' +
                '  <div class="bb_tl_step is-cancelled"><span class="bb_tl_dot"></span>Cancelled</div>' +
                '</div>';
        }
        var prepDone = ordStatus === "PREPARING" || ordStatus === "READY" || ordStatus === "COMPLETED";
        var readyDone = ordStatus === "READY" || ordStatus === "COMPLETED";
        var compDone = ordStatus === "COMPLETED";
        return '' +
            '<div class="bb_order_timeline" aria-label="Order timeline">' +
            '  <div class="bb_tl_step ' + (prepDone ? 'is-done' : '') + '"><span class="bb_tl_dot"></span>Preparing</div>' +
            '  <div class="bb_tl_step ' + (readyDone ? 'is-done' : '') + '"><span class="bb_tl_dot"></span>Ready</div>' +
            '  <div class="bb_tl_step ' + (compDone ? 'is-done' : '') + '"><span class="bb_tl_dot"></span>Completed</div>' +
            '</div>';
    }

    var activeActivityTab = "orders";
    function renderActivityDrawer() {
        var totalBookingsCount = customerReservations.length + customerEvents.length;
        var hasActiveTable = Boolean(myTableState && myTableState.active && myTableState.session);
        var $body = $("#bbActivityBody");
        if (myTableElapsedTimer) {
            clearInterval(myTableElapsedTimer);
            myTableElapsedTimer = null;
        }
        var tabsHtml = '' +
            '<div class="bb_tabs">' +
            '  <button type="button" class="bb_tab_btn ' + (activeActivityTab === "orders" ? "active" : "") + '" data-act-tab="orders"><i class="fa fa-shopping-bag" aria-hidden="true"></i> Orders (' + customerOrders.length + ')</button>' +
            '  <button type="button" class="bb_tab_btn ' + (activeActivityTab === "bookings" ? "active" : "") + '" data-act-tab="bookings"><i class="fa fa-calendar" aria-hidden="true"></i> Bookings (' + totalBookingsCount + ')</button>' +
            '  <button type="button" class="bb_tab_btn ' + (activeActivityTab === "table" ? "active" : "") + '" data-act-tab="table"><i class="fa fa-coffee" aria-hidden="true"></i> My Table' + (hasActiveTable ? ' &bull;' : '') + '</button>' +
            '</div>';

        var content = "";
        if (!currentUser) {
            content = '' +
                '<div class="bb_record_card text-center">' +
                '  <p class="text-muted mb-3">Sign in to view your orders, receipts, table session, and bookings.</p>' +
                '  <button type="button" class="bb_btn_primary btn-sm js-open-account">Login / Sign Up</button>' +
                '</div>';
        } else if (activeActivityTab === "table") {
            if (hasActiveTable) {
                var sess = myTableState.session;
                var sessOrders = sess.orders || [];
                var sessTotal = sessOrders.reduce(function (sum, o) {
                    return o.order_status === "CANCELLED" ? sum : (sum + Number(o.total_amount || 0));
                }, 0);
                var startIso = sess.checked_in_at || sess.started_at || sess.created_at;
                var joinUrl = (sess.session_qr_token && sess.status !== "HOLD")
                    ? (window.location.origin + "/menu/?session_qr=" + encodeURIComponent(sess.session_qr_token))
                    : "";
                var isDeparting = sess.status === "DEPARTURE_REQUESTED";
                var reqsHtml = (myTableState.service_requests || []).slice(0, 5).map(function (r) {
                    return '<div class="d-flex justify-content-between align-items-center py-1" style="border-bottom:1px solid #f1ece4;font-size:12.5px;">' +
                        '<span><strong>' + esc(r.request_type) + '</strong>' + (r.note ? ' &middot; ' + esc(r.note) : '') + '</span>' +
                        '<span class="status_badge ' + statusClass(r.status) + '">' + esc(r.status) + '</span>' +
                        '</div>';
                }).join("");
                var sessOrdersHtml = sessOrders.length ? sessOrders.map(function (o) {
                    return '<div class="d-flex justify-content-between align-items-center py-1" style="border-bottom:1px solid #f1ece4;font-size:12.5px;">' +
                        '<div><strong>' + esc(o.order_number) + '</strong> &middot; <span class="status_badge ' + statusClass(o.order_status) + '">' + esc(o.order_status) + '</span></div>' +
                        '<div class="d-flex align-items-center" style="gap:6px;">' +
                        '  <strong>' + formatINR(o.total_amount) + '</strong>' +
                        '  <button type="button" class="bb_btn_secondary btn-sm" data-view-receipt="' + esc(o.id) + '" style="padding:2px 8px;font-size:11px;">Receipt</button>' +
                        '</div>' +
                        '</div>';
                }).join("") : '<p class="text-muted mb-0" style="font-size:12.5px;">No orders placed in this dining session yet.</p>';

                content = '' +
                    '<div class="bb_record_card">' +
                    '  <div class="d-flex justify-content-between align-items-center mb-2">' +
                    '    <div><strong>' + esc(sess.table_label) + ' &middot; ' + esc(sess.capacity || "") + ' seats</strong><div class="text-muted" style="font-size:12px;">Session <code>' + esc(sess.session_code) + '</code></div></div>' +
                    '    <span class="status_badge ' + (isDeparting ? 'is-preparing' : 'is-confirmed') + '">' + esc(isDeparting ? 'DEPARTURE REQUESTED' : sess.status) + '</span>' +
                    '  </div>' +
                    '  <div class="bb_mytable_metrics">' +
                    '    <div><span class="text-muted" style="font-size:11.5px;display:block;">Dining Time</span><strong id="bbMyTableElapsed">' + esc(formatDurationHMS(startIso)) + '</strong></div>' +
                    '    <div><span class="text-muted" style="font-size:11.5px;display:block;">Session Total</span><strong>' + formatINR(sessTotal) + '</strong></div>' +
                    '  </div>' +
                    '  <div class="bb_mytable_actions mt-3">' +
                    '    <button type="button" class="bb_btn_primary btn-sm" id="bbMyTableOrderMoreBtn">Order More</button>' +
                    '    <button type="button" class="bb_btn_secondary btn-sm" data-table-svc="WATER">Request Water</button>' +
                    '    <button type="button" class="bb_btn_secondary btn-sm" data-table-svc="ASSISTANCE">Call Staff</button>' +
                    '    <button type="button" class="bb_btn_secondary btn-sm" data-table-svc="DEPARTURE" ' + (isDeparting ? 'disabled' : '') + '>' + (isDeparting ? 'Departure Requested' : 'Finish Dining') + '</button>' +
                    (joinUrl ? ('    <button type="button" class="bb_btn_secondary btn-sm" id="bbMyTableShareBtn" data-join-url="' + esc(joinUrl) + '">Copy Join Link</button>') : '') +
                    '  </div>' +
                    (isDeparting ? '<p class="text-muted mt-2 mb-0" style="font-size:12px;">Staff will confirm your departure and release the table.</p>' : '') +
                    '</div>' +
                    '<div class="bb_record_card">' +
                    '  <strong class="d-block mb-2" style="font-size:13.5px;">Session Orders (' + sessOrders.length + ')</strong>' +
                    sessOrdersHtml +
                    '</div>' +
                    (reqsHtml ? ('<div class="bb_record_card"><strong class="d-block mb-2" style="font-size:13.5px;">Service Requests</strong>' + reqsHtml + '</div>') : '');

                myTableElapsedTimer = setInterval(function () {
                    var $el = $("#bbMyTableElapsed");
                    if ($el.length && !document.hidden) {
                        $el.text(formatDurationHMS(startIso));
                    }
                }, 1000);
            } else {
                var wlHtml = (customerWaitlist || []).filter(function (w) { return w.status === "WAITING" || w.status === "NOTIFIED"; }).map(function (w) {
                    return '<div class="bb_record_card d-flex justify-content-between align-items-center">' +
                        '<div><strong>Waiting List &middot; Party of ' + esc(w.guest_count) + '</strong><div class="text-muted" style="font-size:12px;">Status: ' + esc(w.status) + (w.assigned_table_label ? ' &middot; Assigned ' + esc(w.assigned_table_label) : '') + '</div></div>' +
                        '<button type="button" class="bb_btn_secondary btn-sm" data-cancel-waitlist="' + esc(w.id) + '">Cancel</button>' +
                        '</div>';
                }).join("");
                content = '' +
                    '<div class="bb_record_card text-center">' +
                    '  <p class="text-muted mb-2">You do not have an active dine-in table session right now.</p>' +
                    '  <p class="text-muted mb-3" style="font-size:12.5px;">Select a table during checkout or scan a table QR code to check in with your 6-digit PIN.</p>' +
                    '  <a href="/menu/" class="bb_btn_primary btn-sm">Browse Menu</a>' +
                    '</div>' +
                    wlHtml;
            }
        } else if (activeActivityTab === "orders") {
            content = customerOrders.length
                ? customerOrders.map(function (ord) {
                    var summary = (ord.items || []).map(function (it) { return it.quantity + "x " + it.item_name_snapshot; }).join(", ");
                    var pay = (ord.payments && ord.payments[0]) || null;
                    var isZeroSettled = Number(ord.total_amount || 0) <= 0 && !pay;
                    var serviceTxt = ord.table_label || "Counter Pickup";
                    var dateTxt = ord.created_at ? ord.created_at.slice(0, 10) : "";
                    var payStatus = isZeroSettled ? "PAID" : ((pay && pay.payment_status) || "PENDING");
                    var payLabel = isZeroSettled
                        ? "Fully Discounted (" + esc(ord.coupon_code_snapshot || "COUPON") + ")"
                        : esc((pay && pay.payment_method) || "-");
                    var canRetryPay = !isZeroSettled && pay && pay.payment_method && pay.payment_method !== "CASH" &&
                        (payStatus === "PENDING" || payStatus === "FAILED") &&
                        ord.order_status !== "CANCELLED";
                    var txnHtml = (pay && pay.transaction_ref) ? '<div class="text-muted mt-1" style="font-size:12px;">Txn Ref: <code>' + esc(pay.transaction_ref) + '</code></div>' : '';
                    var retryHtml = canRetryPay
                        ? '<button type="button" class="bb_btn_primary btn-sm" data-retry-pay-order="' + esc(ord.id) + '" data-order-number="' + esc(ord.order_number) + '" data-order-total="' + esc(ord.total_amount) + '">Pay with Razorpay</button>'
                        : '';
                    return '' +
                        '<div class="bb_record_card">' +
                        '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                        '    <div><strong>' + esc(ord.order_number) + '</strong> <span class="text-muted" style="font-size:12.5px;">&middot; ' + esc(serviceTxt) + ' &middot; ' + esc(dateTxt) + '</span></div>' +
                        '    <span class="status_badge ' + statusClass(ord.order_status) + '">' + esc(ord.order_status) + '</span>' +
                        '  </div>' +
                        '  <div class="bb_order_items">' + esc(summary || "In-cafe order") + '</div>' +
                        buildOrderTimelineHtml(ord.order_status) +
                        '  <div class="bb_order_footer">' +
                        '    <div><strong>' + formatINR(ord.total_amount) + '</strong> <span class="text-muted" style="font-size:13px;">' + (isZeroSettled ? '&middot; ' : 'via ') + payLabel + '</span> <span class="status_badge ' + statusClass(payStatus) + '">' + esc(isZeroSettled ? "SETTLED" : payStatus) + '</span>' + txnHtml + '</div>' +
                        '    <div class="d-flex flex-wrap" style="gap:6px;">' +
                        retryHtml +
                        '      <button type="button" class="admin_action_btn" data-reorder-order="' + esc(ord.id) + '">Reorder</button>' +
                        '      <a class="admin_action_btn" href="/api/v1/orders/' + esc(ord.id) + '/receipt/?download=1" target="_blank" rel="noopener">Receipt</a>' +
                        '    </div>' +
                        '  </div>' +
                        '</div>';
                }).join("")
                : '<div class="bb_record_card text-center text-muted mb-0">No orders yet. Add menu items to your cart and place an in-cafe order.</div>';
        } else {
            if (!customerReservations.length && !customerEvents.length) {
                content = '<div class="bb_record_card text-center text-muted mb-0">No reservations or event bookings yet. Visit Events &amp; Table to book.</div>';
            } else {
                var resHtml = customerReservations.map(function (r) {
                    return '' +
                        '<div class="bb_record_card">' +
                        '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                        '    <strong>' + esc(r.reservation_code) + ' — Table Reservation</strong>' +
                        '    <span class="status_badge ' + statusClass(r.status) + '">' + esc(r.status) + '</span>' +
                        '  </div>' +
                        '  <p class="mb-1 text-muted" style="font-size:13px;"><i class="fa fa-clock-o" aria-hidden="true"></i> ' + esc(r.reservation_date) + ' at ' + esc((r.start_time || "").slice(0, 5)) + ' (' + esc(r.duration_minutes) + ' min) &middot; ' + esc(r.guest_count) + ' Guests</p>' +
                        '  <div class="bb_order_footer">' +
                        '    <span style="font-size:13.5px;">Table: <strong>' + esc(r.table_label) + '</strong></span>' +
                        (r.can_cancel ? '<button type="button" class="admin_action_btn" data-cancel-reservation="' + esc(r.id) + '">Cancel (2h notice)</button>' : '') +
                        '  </div>' +
                        '</div>';
                }).join("");
                var evtHtml = customerEvents.map(function (ev) {
                    return '' +
                        '<div class="bb_record_card">' +
                        '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                        '    <strong>' + esc(ev.booking_code) + ' — ' + esc(ev.event_type) + '</strong>' +
                        '    <span class="status_badge ' + statusClass(ev.booking_status) + '">' + esc(ev.booking_status) + '</span>' +
                        '  </div>' +
                        '  <p class="mb-1 text-muted" style="font-size:13px;"><i class="fa fa-clock-o" aria-hidden="true"></i> ' + esc(ev.event_date) + ' at ' + esc((ev.start_time || "").slice(0, 5)) + ' (' + esc(ev.duration_minutes) + ' min) &middot; ' + esc(ev.guest_count) + ' Guests</p>' +
                        '  <div class="bb_order_footer">' +
                        '    <span style="font-size:13.5px;">Package: <strong>' + esc(ev.package_name) + '</strong> (' + formatINR(ev.package_price_snapshot) + ') &middot; ' + esc(ev.table_label || "Full Lounge") + '</span>' +
                        (ev.can_cancel ? '<button type="button" class="admin_action_btn" data-cancel-event="' + esc(ev.id) + '">Cancel (24h notice)</button>' : '') +
                        '  </div>' +
                        '</div>';
                }).join("");
                content = resHtml + evtHtml;
            }
        }
        $body.html(tabsHtml + content);
    }

    function renderNotificationsDrawer() {
        var $body = $("#bbNotificationsBody");
        if (!currentUser) {
            $body.html(
                '<div class="bb_record_card text-center">' +
                '  <p class="text-muted mb-3">Sign in to view your order, payment, reservation, and event notifications.</p>' +
                '  <button type="button" class="bb_btn_primary btn-sm js-open-account">Login / Sign Up</button>' +
                '</div>'
            );
            return;
        }
        var headerHtml = '<div class="bb_notif_header">' +
            '  <span class="text-muted" style="font-size:13.5px;"><strong>' + esc(customerUnreadCount) + '</strong> unread</span>' +
            (customerUnreadCount > 0 ? '<button type="button" class="admin_action_btn" id="bbMarkAllReadBtn">Mark all as read</button>' : '') +
            '</div>';
        var listHtml = customerNotifications.length
            ? customerNotifications.map(function (n) {
                var dateTxt = n.created_at ? n.created_at.slice(0, 16).replace("T", " ") : "";
                var targetTab = (n.notification_type === "RESERVATION" || n.notification_type === "EVENT_BOOKING") ? "bookings" : "orders";
                return '' +
                    '<div class="bb_notif_item ' + (n.is_read ? '' : 'is-unread') + '" data-read-notif="' + esc(n.id) + '">' +
                    '  <button type="button" class="bb_notif_dismiss" data-dismiss-notif="' + esc(n.id) + '" aria-label="Dismiss notification" title="Dismiss">&times;</button>' +
                    '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                    '    <strong>' + (n.is_read ? '' : '<span class="bb_notif_dot" aria-hidden="true"></span>') + esc(n.title) + '</strong>' +
                    '    <small class="text-muted">' + esc(dateTxt) + '</small>' +
                    '  </div>' +
                    '  <p class="mb-2" style="font-size:13.5px;">' + esc(n.message) + '</p>' +
                    '  <button type="button" class="admin_action_btn" data-notif-goto="' + targetTab + '">View in My Activity</button>' +
                    '</div>';
            }).join("")
            : '<div class="bb_record_card text-center text-muted mb-0">No notifications yet.</div>';
        $body.html(headerHtml + listHtml);
    }

    // Dynamic Public Menu Loader (home.html & menu.html)
    function loadPublicMenu() {
        var $grid = $("#dynamicMenuGrid");
        if (!$grid.length) {
            return;
        }
        var $state = $("#menuStateBox");
        var isFeatured = $grid.attr("data-featured") === "true";
        var itemsUrl = isFeatured ? "/api/v1/menu/items/?featured=true" : "/api/v1/menu/items/";

        $state.text("Loading menu...").show();
        Promise.all([
            fetch("/api/v1/menu/categories/", { credentials: "same-origin" }).then(function (r) {
                if (!r.ok) { throw new Error("Failed to load categories"); }
                return r.json();
            }),
            fetch(itemsUrl, { credentials: "same-origin" }).then(function (r) {
                if (!r.ok) { throw new Error("Failed to load menu items"); }
                return r.json();
            })
        ])
            .then(function (results) {
                var categories = results[0] || [];
                var items = results[1] || [];

                var $filters = $("#dynamicMenuFilters");
                if ($filters.length) {
                    var pills = '<li class="active" data-filter="*" role="button" tabindex="0" aria-pressed="true">All</li>';
                    categories.forEach(function (cat) {
                        pills += '<li data-filter=".' + esc(cat.slug) + '" role="button" tabindex="0" aria-pressed="false">' + esc(cat.name) + '</li>';
                    });
                    $filters.html(pills);
                }

                if (!items.length) {
                    $grid.empty();
                    $state.text("No menu items are currently available.").show();
                    $(".menu_count_label").text("Showing 0 items");
                    return;
                }

                $state.hide();
                var cards = items.map(function (it) {
                    var availBadge = it.is_available
                        ? '<span class="item_avail">Available</span>'
                        : '<span class="item_avail is-out">Sold out</span>';
                    var disabledAttrs = it.is_available ? "" : ' aria-disabled="true" style="opacity:0.45;"';
                    var priceVal = Number(it.selling_price || it.price || 0);
                    var priceText = formatINR(priceVal);
                    var srcsetAttr = it.image_srcset
                        ? ' srcset="' + esc(it.image_srcset) + '" sizes="(max-width: 767px) 48vw, 320px"'
                        : '';
                    return '' +
                        '<div class="col-6 menu-item-col ' + esc(it.category_slug) + '">' +
                        '  <div class="box">' +
                        '    <div class="img-box"><img src="' + esc(it.image_url) + '"' + srcsetAttr + ' alt="' + esc(it.name) + '" loading="lazy" decoding="async"></div>' +
                        '    <div class="detail-box">' +
                        '      <div class="item_meta_row"><h5>' + esc(it.name) + '</h5>' + availBadge + '</div>' +
                        '      <p>' + esc(it.description) + '</p>' +
                        '      <div class="options"><h6>' + priceText + '</h6>' +
                        '        <div class="option_actions">' +
                        '          <button type="button" class="menu_buy_btn" data-item-id="' + it.id + '" data-item="' + esc(it.name) + '" data-price="' + priceVal + '" aria-label="Order ' + esc(it.name) + ' now"' + disabledAttrs + '>Order</button>' +
                        '          <a href="#" class="menu_demo_btn" data-item-id="' + it.id + '" data-item="' + esc(it.name) + '" data-price="' + priceVal + '" aria-label="Add ' + esc(it.name) + ' to cart"' + disabledAttrs + '><i class="fa fa-shopping-cart" aria-hidden="true"></i></a>' +
                        '        </div>' +
                        '      </div>' +
                        '    </div>' +
                        '  </div>' +
                        '</div>';
                }).join("");

                $grid.html(cards);

                var hashMap = {
                    "#coffee": ".coffee",
                    "#cold-coffee": ".cold-coffee",
                    "#tea": ".tea-and-beverages",
                    "#snacks": ".cafe-snacks",
                    "#desserts": ".desserts-and-bakery"
                };
                var initHash = hashMap[window.location.hash];
                if (initHash) {
                    var $target = $('.filters_menu li[data-filter="' + initHash + '"]');
                    if ($target.length) {
                        $target.trigger("click");
                        return;
                    }
                }
                applyMenuFilter();
            })
            .catch(function () {
                $grid.empty();
                $state.text("Unable to load menu right now. Please refresh and try again.").show();
                $(".menu_count_label").text("");
            });
    }

    // Menu filter + search (works with zero external CDN dependency)
    var activeFilter = "*";
    function applyMenuFilter() {
        var $grid = $(".grid");
        if (!$grid.length) {
            return;
        }
        var q = $.trim($("#menuSearchInput").val() || "").toLowerCase();
        var visible = 0;

        $grid.find(".menu-item-col").each(function () {
            var $col = $(this);
            var matchesCat = activeFilter === "*" || $col.is(activeFilter);
            var text = $col.text().toLowerCase();
            var matchesQuery = !q || text.indexOf(q) >= 0;
            if (matchesCat && matchesQuery) {
                $col.css("display", "flex");
                visible += 1;
            } else {
                $col.css("display", "none");
            }
        });

        var activeLabel = $.trim($(".filters_menu li.active").text()) || "All";
        var countText = "Showing " + visible + " " + (activeLabel === "All" ? "items" : activeLabel.toLowerCase() + " items");
        if (q) {
            countText += ' matching "' + q + '"';
        }
        $(".menu_count_label").text(countText);
        if ($grid.children().length > 0 && visible === 0) {
            $("#menuStateBox").text("No items match your search. Clear the search box or select All categories.").show();
        } else if ($grid.children().length > 0) {
            $("#menuStateBox").hide();
        }
    }

    // Render saved bookings list on book.html from MySQL APIs
    function renderSavedBookings() {
        var $wrap = $("#savedBookingsList");
        if (!$wrap.length) {
            return;
        }
        if (!currentUser) {
            $wrap.html('<p class="text-muted">Sign in to view and manage your table reservations and event bookings.</p>');
            return;
        }
        if (!customerReservations.length && !customerEvents.length) {
            $wrap.html('<p class="text-muted">No reservations or event bookings yet.</p>');
            return;
        }
        var resCards = customerReservations.map(function (r) {
            return '' +
                '<div class="bb_record_card">' +
                '  <div class="d-flex justify-content-between align-items-center mb-1 flex-wrap" style="gap:6px;">' +
                '    <strong>' + esc(r.reservation_code) + ' — Table Reservation</strong>' +
                '    <span class="status_badge ' + statusClass(r.status) + '">' + esc(r.status) + '</span>' +
                '  </div>' +
                '  <p class="mb-1">' + esc(r.table_label) + ' &middot; ' + esc(r.reservation_date) + ' at ' + esc((r.start_time || "").slice(0, 5)) + ' &middot; ' + esc(r.guest_count) + ' Guests</p>' +
                (r.special_request ? '<p class="mb-1 text-muted">Note: ' + esc(r.special_request) + '</p>' : '') +
                (r.can_cancel ? '<button type="button" class="admin_action_btn" data-cancel-reservation="' + esc(r.id) + '">Cancel Reservation</button>' : '') +
                '</div>';
        });
        var evtCards = customerEvents.map(function (ev) {
            return '' +
                '<div class="bb_record_card">' +
                '  <div class="d-flex justify-content-between align-items-center mb-1 flex-wrap" style="gap:6px;">' +
                '    <strong>' + esc(ev.booking_code) + ' — ' + esc(ev.event_type) + '</strong>' +
                '    <span class="status_badge ' + statusClass(ev.booking_status) + '">' + esc(ev.booking_status) + '</span>' +
                '  </div>' +
                '  <p class="mb-1">' + esc(ev.package_name) + ' (' + formatINR(ev.package_price_snapshot) + ') &middot; ' + esc(ev.event_date) + ' at ' + esc((ev.start_time || "").slice(0, 5)) + ' &middot; ' + esc(ev.guest_count) + ' Guests</p>' +
                '  <p class="mb-1 text-muted">Seating: ' + esc(ev.table_label || "Full Lounge") + (ev.special_request ? ' | Note: ' + esc(ev.special_request) : '') + '</p>' +
                (ev.can_cancel ? '<button type="button" class="admin_action_btn" data-cancel-event="' + esc(ev.id) + '">Cancel Event</button>' : '') +
                '</div>';
        });
        $wrap.html(resCards.concat(evtCards).join(""));
    }

    // Render published feedback & eligible order selector on home.html from MySQL APIs
    function renderFeedbackList() {
        var $list = $("#submittedFeedbackList");
        if ($list.length) {
            if (!publicFeedback.length) {
                $list.html('<p class="text-muted">No guest reviews published yet.</p>');
            } else {
                $list.html(publicFeedback.slice(0, 6).map(function (fb) {
                    var stars = "";
                    for (var i = 1; i <= 5; i++) {
                        stars += i <= Number(fb.rating) ? "&#9733;" : "&#9734;";
                    }
                    var dateTxt = fb.created_at ? fb.created_at.slice(0, 10) : "";
                    return '' +
                        '<div class="bb_record_card mb-0">' +
                        '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                        '    <strong>' + esc(fb.author_display_name) + '</strong>' +
                        '    <span style="color:#c48825;">' + stars + '</span>' +
                        '  </div>' +
                        '  <p class="mb-1">' + esc(fb.review) + '</p>' +
                        '  <small class="text-muted">Verified Order ' + esc(fb.order_number) + ' &middot; ' + esc(dateTxt) + '</small>' +
                        '</div>';
                }).join(""));
            }
        }

        var $sel = $("#fbOrderSelect");
        if ($sel.length) {
            if (!currentUser) {
                $sel.html('<option value="">Sign in to review a completed order</option>');
            } else if (!eligibleFeedbackOrders.length) {
                $sel.html('<option value="">No unreviewed completed orders available</option>');
            } else {
                $sel.html(
                    '<option value="">Select a completed order</option>' +
                    eligibleFeedbackOrders.map(function (o) {
                        return '<option value="' + esc(o.id) + '">' + esc(o.order_number) + ' — ' + formatINR(o.total_amount) + '</option>';
                    }).join("")
                );
            }
        }

        var $myList = $("#myFeedbackList");
        if ($myList.length) {
            if (!currentUser || !customerFeedback.length) {
                $myList.html("");
            } else {
                $myList.html(
                    '<h5 class="mb-2">Your Submitted Reviews</h5>' +
                    customerFeedback.map(function (fb) {
                        var stars = "";
                        for (var i = 1; i <= 5; i++) {
                            stars += i <= Number(fb.rating) ? "&#9733;" : "&#9734;";
                        }
                        return '' +
                            '<div class="bb_record_card">' +
                            '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                            '    <strong>' + esc(fb.feedback_code) + ' (' + esc(fb.order_number) + ')</strong>' +
                            '    <span style="color:#c48825;">' + stars + '</span>' +
                            '  </div>' +
                            '  <p class="mb-1">' + esc(fb.review) + '</p>' +
                            '  <small class="text-muted">' + (fb.is_published ? 'Published on website' : 'Hidden by admin') + '</small>' +
                            '</div>';
                    }).join("")
                );
            }
        }
    }

    // Admin Portal Dashboard rendering (admin_base.html & subpages)
    function renderAdminReservationRows(list) {
        if (!list.length) {
            return '<tr><td colspan="7" class="text-muted text-center py-3">No table reservations found.</td></tr>';
        }
        return list.map(function (r) {
            var actions = '';
            if (r.status === "PENDING") {
                actions = '<button type="button" class="admin_action_btn" data-admin-res-status="CONFIRMED" data-admin-res-id="' + esc(r.id) + '">Confirm</button> ' +
                    '<button type="button" class="admin_action_btn" data-admin-res-status="CANCELLED" data-admin-res-id="' + esc(r.id) + '">Cancel</button>';
            } else if (r.status === "CONFIRMED") {
                actions = '<button type="button" class="admin_action_btn" data-admin-res-status="COMPLETED" data-admin-res-id="' + esc(r.id) + '">Complete</button> ' +
                    '<button type="button" class="admin_action_btn" data-admin-res-status="CANCELLED" data-admin-res-id="' + esc(r.id) + '">Cancel</button>';
            } else {
                actions = '<span class="text-muted">—</span>';
            }
            return '' +
                '<tr>' +
                '  <td><strong>' + esc(r.reservation_code) + '</strong></td>' +
                '  <td>' + esc(r.customer_name) + '</td>' +
                '  <td>' + esc(r.table_label) + '</td>' +
                '  <td>' + esc(r.reservation_date) + ' &middot; ' + esc((r.start_time || "").slice(0, 5)) + '</td>' +
                '  <td>' + esc(r.guest_count) + '</td>' +
                '  <td><span class="status_badge ' + statusClass(r.status) + '">' + esc(r.status) + '</span></td>' +
                '  <td>' + actions + '</td>' +
                '</tr>';
        }).join("");
    }

    function renderAdminEventRows(list) {
        if (!list.length) {
            return '<tr><td colspan="7" class="text-muted text-center py-3">No event bookings found.</td></tr>';
        }
        return list.map(function (ev) {
            var actions = '';
            if (ev.booking_status === "PENDING") {
                actions = '<button type="button" class="admin_action_btn" data-admin-evt-status="CONFIRMED" data-admin-evt-id="' + esc(ev.id) + '">Confirm</button> ' +
                    '<button type="button" class="admin_action_btn" data-admin-evt-status="CANCELLED" data-admin-evt-id="' + esc(ev.id) + '">Cancel</button>';
            } else if (ev.booking_status === "CONFIRMED") {
                actions = '<button type="button" class="admin_action_btn" data-admin-evt-status="COMPLETED" data-admin-evt-id="' + esc(ev.id) + '">Complete</button> ' +
                    '<button type="button" class="admin_action_btn" data-admin-evt-status="CANCELLED" data-admin-evt-id="' + esc(ev.id) + '">Cancel</button>';
            } else {
                actions = '<span class="text-muted">—</span>';
            }
            return '' +
                '<tr>' +
                '  <td><strong>' + esc(ev.booking_code) + '</strong></td>' +
                '  <td>' + esc(ev.customer_name) + '</td>' +
                '  <td>' + esc(ev.event_type) + ' (' + esc(ev.package_name) + ')</td>' +
                '  <td>' + esc(ev.event_date) + ' &middot; ' + esc((ev.start_time || "").slice(0, 5)) + '</td>' +
                '  <td>' + esc(ev.guest_count) + '</td>' +
                '  <td><span class="status_badge ' + statusClass(ev.booking_status) + '">' + esc(ev.booking_status) + '</span></td>' +
                '  <td>' + actions + '</td>' +
                '</tr>';
        }).join("");
    }

    function loadAdminBookingsPortal() {
        return Promise.all([
            apiRequest("GET", "/api/v1/admin/reservations/").catch(function () { return []; }),
            apiRequest("GET", "/api/v1/admin/events/").catch(function () { return []; })
        ]).then(function (results) {
            var resList = results[0] || [];
            var evtList = results[1] || [];
            $("#statTotalBookings").text(resList.length + evtList.length);
            if ($("#adminReservationsTbody").length) {
                $("#adminReservationsTbody").html(renderAdminReservationRows(resList));
            }
            if ($("#adminBookingsTbody").length) {
                $("#adminBookingsTbody").html(renderAdminEventRows(evtList));
            }
            if ($("#adminRecentBookingsTbody").length) {
                var combined = resList.map(function (r) {
                    return { code: r.reservation_code, name: r.customer_name, kind: "Table (" + r.table_label + ")", status: r.status };
                }).concat(evtList.map(function (ev) {
                    return { code: ev.booking_code, name: ev.customer_name, kind: ev.event_type, status: ev.booking_status };
                })).slice(0, 5);
                $("#adminRecentBookingsTbody").html(
                    combined.length ? combined.map(function (b) {
                        return '' +
                            '<tr>' +
                            '  <td><strong>' + esc(b.code) + '</strong></td>' +
                            '  <td>' + esc(b.name) + '</td>' +
                            '  <td>' + esc(b.kind) + '</td>' +
                            '  <td><span class="status_badge ' + statusClass(b.status) + '">' + esc(b.status) + '</span></td>' +
                            '</tr>';
                    }).join("") : '<tr><td colspan="4" class="text-muted text-center py-3">No bookings yet.</td></tr>'
                );
            }
        });
    }

    function loadAdminFeedbackPortal() {
        var params = [];
        var search = $.trim($("#admFbSearch").val() || "");
        var rating = $("#admFbRating").val() || "";
        var published = $("#admFbPublished").val() || "";
        if (search) { params.push("search=" + encodeURIComponent(search)); }
        if (rating) { params.push("rating=" + encodeURIComponent(rating)); }
        if (published) { params.push("published=" + encodeURIComponent(published)); }
        var qs = params.length ? ("?" + params.join("&")) : "";

        return apiRequest("GET", "/api/v1/admin/feedback/" + qs)
            .then(function (data) {
                var list = (data && data.results) || [];
                var avg = (data && data.average_rating != null) ? Number(data.average_rating).toFixed(1) : "0.0";
                $("#statAvgRating").text(avg + " / 5");
                if ($("#adminFeedbackTbody").length) {
                    $("#adminFeedbackTbody").html(
                        list.length ? list.map(function (fb) {
                            var badge = fb.is_published
                                ? '<span class="status_badge is-paid">Published</span>'
                                : '<span class="status_badge is-cancelled">Hidden</span>';
                            var toggleText = fb.is_published ? "Hide" : "Publish";
                            var nextPub = fb.is_published ? "false" : "true";
                            return '' +
                                '<tr>' +
                                '  <td><strong>' + esc(fb.feedback_code) + '</strong></td>' +
                                '  <td>' + esc(fb.customer_name) + '</td>' +
                                '  <td>' + esc(fb.order_number) + '</td>' +
                                '  <td>' + esc(fb.rating) + ' / 5</td>' +
                                '  <td>' + esc(fb.review) + '</td>' +
                                '  <td>' + badge + '</td>' +
                                '  <td><button type="button" class="admin_action_btn" data-toggle-fb-id="' + esc(fb.id) + '" data-toggle-fb-pub="' + nextPub + '">' + toggleText + '</button></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="7" class="text-muted text-center py-3">No feedback matches the current filter.</td></tr>'
                    );
                }
            })
            .catch(function () {});
    }

    var admCustPage = 1;

    function renderSalesChart($target, series, maxBars) {
        if (!$target.length) {
            return;
        }
        var list = series || [];
        if (!list.length) {
            $target.html('<p class="text-muted mb-0">No sales data in selected range.</p>');
            return;
        }
        var maxRev = list.reduce(function (m, row) {
            var v = Number(row.revenue || 0);
            return v > m ? v : m;
        }, 0);
        var displaySeries = list.slice(-(maxBars || 14));
        $target.html(displaySeries.map(function (pt) {
            var rev = Number(pt.revenue || 0);
            var h = maxRev > 0 ? Math.max(6, Math.round((rev / maxRev) * 110)) : 6;
            var lbl = (pt.date || "").slice(5);
            return '<div class="bb_chart_col" title="' + esc(pt.date) + ': ' + formatINR(rev) + ' (' + pt.orders_count + ' orders)">' +
                '<div class="bb_chart_bar" style="height:' + h + 'px;"></div>' +
                '<span class="bb_chart_label">' + esc(lbl) + '</span>' +
                '</div>';
        }).join(""));
    }

    function loadAdminDashboardPortal() {
        return apiRequest("GET", "/api/v1/admin/dashboard/")
            .then(function (d) {
                animateStatCounter($("#statTodayRevenue"), d.today_revenue, "₹");
                $("#statTotalRevenue").text(formatINR(d.total_revenue));
                $("#statRefundedTotal").text(formatINR(d.refunded_total));
                $("#statPendingPayments").text(d.pending_payments_count + " (" + formatINR(d.pending_payments_amount) + ")");
                animateStatCounter($("#statTotalOrders"), d.total_orders, "");
                $("#statPendingOrders").text(d.pending_orders);
                $("#statUpcomingBookings").text(d.upcoming_bookings);
                animateStatCounter($("#statTotalCustomers"), d.total_customers, "");
                $("#statAvgRating").text(Number(d.average_rating || 0).toFixed(1) + " / 5");
                $("#statCouponDiscounts").text(formatINR(d.total_coupon_discounts || 0));
                $("#statMarkupAmount").text(formatINR(d.total_markup_amount || 0));
                $("#statZeroValueOrders").text(d.zero_value_orders_count || 0);

                renderSalesChart($("#adminDashboardSalesChart"), d.daily_sales || [], 7);

                if ($("#adminRecentOrdersTbody").length) {
                    var rOrders = d.recent_orders || [];
                    $("#adminRecentOrdersTbody").html(
                        rOrders.length ? rOrders.map(function (ord) {
                            var freeBadge = ord.is_zero_value ? ' <span class="badge badge-success">Free</span>' : "";
                            return '' +
                                '<tr>' +
                                '  <td><strong>' + esc(ord.order_number) + '</strong></td>' +
                                '  <td>' + esc(ord.customer_name) + '</td>' +
                                '  <td>' + formatINR(ord.total_amount) + freeBadge + '</td>' +
                                '  <td><span class="status_badge ' + statusClass(ord.order_status) + '">' + esc(ord.order_status) + '</span></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="4" class="text-muted text-center py-3">No orders yet.</td></tr>'
                    );
                }

                var upcomingList = d.upcoming_bookings_list || d.recent_bookings || [];
                if ($("#adminUpcomingBookingsTbody").length) {
                    $("#adminUpcomingBookingsTbody").html(
                        upcomingList.length ? upcomingList.map(function (b) {
                            return '' +
                                '<tr>' +
                                '  <td><strong>' + esc(b.code) + '</strong><br><small class="text-muted">' + esc(b.kind) + '</small></td>' +
                                '  <td>' + esc(b.customer_name) + '</td>' +
                                '  <td>' + esc(b.date) + (b.time ? '<br><small class="text-muted">' + esc(b.time) + '</small>' : '') + '</td>' +
                                '  <td><span class="status_badge ' + statusClass(b.status) + '">' + esc(b.status) + '</span></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="4" class="text-muted text-center py-3">No upcoming bookings.</td></tr>'
                    );
                }

                if ($("#adminRecentBookingsTbody").length) {
                    var rBookings = d.recent_bookings || [];
                    $("#adminRecentBookingsTbody").html(
                        rBookings.length ? rBookings.map(function (b) {
                            return '' +
                                '<tr>' +
                                '  <td><strong>' + esc(b.code) + '</strong></td>' +
                                '  <td>' + esc(b.customer_name) + '</td>' +
                                '  <td>' + esc(b.kind) + '</td>' +
                                '  <td><span class="status_badge ' + statusClass(b.status) + '">' + esc(b.status) + '</span></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="4" class="text-muted text-center py-3">No bookings yet.</td></tr>'
                    );
                }
            })
            .catch(function () {});
    }

    function loadAdminCustomersPortal(page) {
        admCustPage = page || 1;
        var params = ["page=" + admCustPage, "page_size=10"];
        var search = $.trim($("#admCustSearch").val() || "");
        var statusVal = $("#admCustStatus").val() || "";
        if (search) { params.push("search=" + encodeURIComponent(search)); }
        if (statusVal) { params.push("status=" + encodeURIComponent(statusVal)); }

        return apiRequest("GET", "/api/v1/admin/customers/?" + params.join("&"))
            .then(function (data) {
                var list = (data && data.results) || [];
                $("#adminUsersTbody").html(
                    list.length ? list.map(function (c) {
                        return '' +
                            '<tr>' +
                            '  <td><strong>' + esc(c.customer_code) + '</strong></td>' +
                            '  <td>' + esc(c.full_name) + '</td>' +
                            '  <td>' + esc(c.email) + '</td>' +
                            '  <td>' + esc(c.phone_no) + '</td>' +
                            '  <td>' + esc(c.orders_count) + '</td>' +
                            '  <td>' + formatINR(c.paid_spend) + '</td>' +
                            '  <td>' + esc(c.bookings_count) + '</td>' +
                            '</tr>';
                    }).join("") : '<tr><td colspan="7" class="text-muted text-center py-3">No matching customers found.</td></tr>'
                );
                $("#admCustPageInfo").text("Page " + (data.page || 1) + " of " + (data.total_pages || 1) + " (" + (data.count || 0) + " customers)");
                $("#admCustPrevBtn").prop("disabled", !data.has_previous);
                $("#admCustNextBtn").prop("disabled", !data.has_next);
            })
            .catch(function () {
                $("#adminUsersTbody").html('<tr><td colspan="7" class="text-muted text-center py-3">Unable to load customers.</td></tr>');
            });
    }

    var admRepType = "overview";
    var admRepPage = 1;

    var REPORT_META = {
        orders: {
            title: "Orders Report",
            sorts: [["", "Newest First"], ["total_desc", "Total High → Low"], ["total_asc", "Total Low → High"], ["discount_desc", "Discount High → Low"]],
            headers: ["Order #", "Customer", "Service", "Status", "Payment", "Subtotal", "Markup", "Discount", "Total", "Date (IST)"]
        },
        payments: {
            title: "Payments Report",
            sorts: [["", "Newest First"], ["amount_desc", "Amount High → Low"], ["amount_asc", "Amount Low → High"]],
            headers: ["Order #", "Customer", "Method", "Status", "Amount", "Gateway Ref", "Created (IST)", "Paid (IST)"]
        },
        menu: {
            title: "Menu Performance Report (Historical Snapshots)",
            sorts: [["", "Qty Sold High → Low"], ["revenue_desc", "Revenue High → Low"], ["name_asc", "Name A → Z"]],
            headers: ["Item", "Category", "Qty Sold", "Base Total", "Markup Total", "Selling Total"]
        },
        markups: {
            title: "Markup Snapshot Report (Not Net Profit)",
            sorts: [["", "Newest First"], ["markup_desc", "Markup High → Low"], ["markup_asc", "Markup Low → High"]],
            headers: ["Order #", "Item", "Qty", "Base Amt", "Markup %", "Markup Amt", "Selling Amt", "Date (IST)"]
        },
        coupons: {
            title: "Coupon Redemption Report",
            sorts: [["", "Newest Coupons"], ["discount_desc", "Discount Given High → Low"], ["uses_desc", "Most Redeemed"]],
            headers: ["Code", "Title", "Type", "Value", "Applied", "Released", "Discount Given", "Net Orders", "Active"]
        },
        customers: {
            title: "Customer Activity Report",
            sorts: [["", "Paid Spend High → Low"], ["orders_desc", "Most Orders"], ["name_asc", "Name A → Z"]],
            headers: ["Customer Code", "Name", "Orders", "Bookings", "Discounts", "Paid Spend"]
        },
        bookings: {
            title: "Reservations & Event Bookings Report",
            sorts: [["", "Date Newest → Oldest"], ["date_asc", "Date Oldest → Newest"], ["status_asc", "Status A → Z"]],
            headers: ["Code", "Type", "Guest", "Details", "Date", "Time", "Status"]
        },
        feedback: {
            title: "Customer Feedback Report",
            sorts: [["", "Newest First"], ["rating_desc", "Rating High → Low"], ["rating_asc", "Rating Low → High"]],
            headers: ["Order #", "Customer Code", "Rating", "Published", "Comment", "Date (IST)"]
        }
    };

    function syncReportSortOptions(type) {
        var $sort = $("#admRepSort");
        if (!$sort.length || !REPORT_META[type]) {
            return;
        }
        var current = $sort.val() || "";
        var opts = REPORT_META[type].sorts || [];
        var validVals = opts.map(function (o) { return o[0]; });
        $sort.html(opts.map(function (o) {
            return '<option value="' + esc(o[0]) + '">' + esc(o[1]) + '</option>';
        }).join(""));
        $sort.val(validVals.indexOf(current) >= 0 ? current : "");
    }

    function renderReportDetailSection(type, sec) {
        var meta = REPORT_META[type];
        if (!meta || !sec) {
            return;
        }
        $("#repDetailTitle").text(meta.title);
        $("#adminReportDetailThead").html(
            "<tr>" + meta.headers.map(function (h) { return "<th>" + esc(h) + "</th>"; }).join("") + "</tr>"
        );
        var rows = sec.results || [];
        var colSpan = meta.headers.length;
        var html = "";
        if (!rows.length) {
            html = '<tr><td colspan="' + colSpan + '" class="text-muted text-center py-3">No matching records in selected range.</td></tr>';
        } else {
            html = rows.map(function (r) {
                if (type === "orders") {
                    var freeTag = r.is_zero_value ? ' <span class="badge badge-success">Free</span>' : "";
                    return "<tr><td><strong>" + esc(r.order_number) + "</strong></td><td>" + esc(r.customer_code) + " (" + esc(r.customer_name) + ")</td><td>" + esc(r.service_type) + '</td><td><span class="status_badge ' + statusClass(r.order_status) + '">' + esc(r.order_status) + "</span></td><td>" + esc(r.payment_status) + "</td><td>" + formatINR(r.subtotal_amount) + "</td><td>" + formatINR(r.markup_amount) + "</td><td>" + formatINR(r.discount_amount) + " (" + esc(r.coupon_code) + ")</td><td><strong>" + formatINR(r.total_amount) + "</strong>" + freeTag + "</td><td>" + esc(r.created_at_ist) + "</td></tr>";
                }
                if (type === "payments") {
                    return "<tr><td><strong>" + esc(r.order_number) + "</strong></td><td>" + esc(r.customer_code) + "</td><td>" + esc(r.payment_method) + '</td><td><span class="status_badge ' + statusClass(r.payment_status) + '">' + esc(r.payment_status) + "</span></td><td>" + formatINR(r.amount) + "</td><td>" + esc(r.gateway_ref) + "</td><td>" + esc(r.created_at_ist) + "</td><td>" + esc(r.paid_at_ist) + "</td></tr>";
                }
                if (type === "menu") {
                    return "<tr><td><strong>" + esc(r.item_name) + "</strong></td><td>" + esc(r.category) + "</td><td>" + esc(r.quantity_sold) + "</td><td>" + formatINR(r.base_total) + "</td><td>" + formatINR(r.markup_total) + "</td><td><strong>" + formatINR(r.selling_total) + "</strong></td></tr>";
                }
                if (type === "markups") {
                    return "<tr><td><strong>" + esc(r.order_number) + "</strong></td><td>" + esc(r.item_name) + "</td><td>" + esc(r.quantity) + "</td><td>" + formatINR(r.base_amount) + "</td><td>" + esc(r.markup_percentage) + "%</td><td><strong>" + formatINR(r.markup_amount) + "</strong></td><td>" + formatINR(r.selling_amount) + "</td><td>" + esc(r.created_at_ist) + "</td></tr>";
                }
                if (type === "coupons") {
                    var valLbl = r.discount_type === "PERCENT" ? (esc(r.discount_value) + "%") : formatINR(r.discount_value);
                    return "<tr><td><strong>" + esc(r.code) + "</strong></td><td>" + esc(r.title) + "</td><td>" + esc(r.discount_type) + "</td><td>" + valLbl + "</td><td>" + esc(r.applied_count) + "</td><td>" + esc(r.released_count) + "</td><td><strong>" + formatINR(r.total_discount_given) + "</strong></td><td>" + formatINR(r.net_orders_total) + "</td><td>" + (r.is_active ? "Yes" : "No") + "</td></tr>";
                }
                if (type === "customers") {
                    return "<tr><td><strong>" + esc(r.customer_code) + "</strong></td><td>" + esc(r.full_name) + "</td><td>" + esc(r.orders_count) + "</td><td>" + esc(r.bookings_count) + "</td><td>" + formatINR(r.discounts_received) + "</td><td><strong>" + formatINR(r.paid_spend) + "</strong></td></tr>";
                }
                if (type === "bookings") {
                    return "<tr><td><strong>" + esc(r.code) + "</strong></td><td>" + esc(r.booking_type) + "</td><td>" + esc(r.customer_name) + " (" + esc(r.customer_code) + ")</td><td>" + esc(r.details) + "</td><td>" + esc(r.date) + "</td><td>" + esc(r.time) + '</td><td><span class="status_badge ' + statusClass(r.status) + '">' + esc(r.status) + "</span></td></tr>";
                }
                return "<tr><td><strong>" + esc(r.order_number) + "</strong></td><td>" + esc(r.customer_code) + "</td><td>" + esc(r.rating) + " / 5</td><td>" + (r.is_published ? "Published" : "Hidden") + "</td><td>" + esc(r.comment) + "</td><td>" + esc(r.created_at_ist) + "</td></tr>";
            }).join("");
        }
        $("#adminReportDetailTbody").html(html);
        $("#admRepPageInfo").text("Page " + (sec.page || 1) + " of " + (sec.total_pages || 1) + " (" + (sec.count || 0) + " records)");
        $("#admRepPrevBtn").prop("disabled", !sec.has_previous);
        $("#admRepNextBtn").prop("disabled", !sec.has_next);
    }

    function buildReportQueryString(includeTabParams) {
        var period = $("#admRepPeriod").val() || "monthly";
        var qs = "period=" + encodeURIComponent(period);
        if (period === "custom") {
            var s = $("#admRepStart").val();
            var e = $("#admRepEnd").val();
            if (s) { qs += "&start_date=" + encodeURIComponent(s); }
            if (e) { qs += "&end_date=" + encodeURIComponent(e); }
        }
        if (includeTabParams !== false) {
            qs += "&report_type=" + encodeURIComponent(admRepType || "overview");
            var search = $.trim($("#admRepSearch").val() || "");
            if (search) { qs += "&search=" + encodeURIComponent(search); }
            var sortVal = $("#admRepSort").val() || "";
            if (sortVal) { qs += "&sort=" + encodeURIComponent(sortVal); }
            qs += "&page=" + encodeURIComponent(admRepPage || 1) + "&page_size=10";
        }
        return qs;
    }

    function loadAdminReportsPortal(page) {
        admRepPage = page || 1;
        return apiRequest("GET", "/api/v1/admin/reports/?" + buildReportQueryString(true))
            .then(function (rep) {
                var s = rep.summary || {};
                $("#repCollectedRevenue").text(formatINR(s.collected_revenue));
                $("#repCompletedSales").text(formatINR(s.completed_sales_amount));
                $("#repTotalOrders").text(s.total_orders || 0);
                $("#repPendingAmount").text(formatINR(s.pending_payments_amount));
                $("#repRefundedAmount").text(formatINR(s.refunded_amount));
                $("#repCouponDiscounts").text(formatINR(s.total_coupon_discounts));
                $("#repMarkupAmount").text(formatINR(s.total_markup_amount));
                $("#repZeroValueOrders").text(s.zero_value_orders_count || 0);
                $("#repRangeLabel").text((rep.start_date || "") + " to " + (rep.end_date || "") + " (IST)");

                if (admRepType === "overview") {
                    $("#repOverviewSection").show();
                    $("#repDetailSection").hide();
                    renderSalesChart($("#adminSalesChart"), rep.daily_sales || [], 14);

                    var pop = rep.popular_items || [];
                    $("#adminReportPopularTbody").html(
                        pop.length ? pop.map(function (it) {
                            return '<tr><td><strong>' + esc(it.item_name) + '</strong></td><td>' + esc(it.quantity_sold) + '</td><td>' + formatINR(it.revenue) + '</td></tr>';
                        }).join("") : '<tr><td colspan="3" class="text-muted text-center py-3">No paid item sales in this range.</td></tr>'
                    );

                    var payRows = rep.payment_breakdown || [];
                    $("#adminReportPaymentsTbody").html(
                        payRows.length ? payRows.map(function (p) {
                            return '<tr><td><strong>' + esc(p.label) + '</strong></td><td>' + formatINR(p.paid_amount) + ' (' + p.paid_count + ')</td><td>' + formatINR(p.pending_amount) + '</td><td>' + formatINR(p.refunded_amount) + '</td></tr>';
                        }).join("") : '<tr><td colspan="4" class="text-muted text-center py-3">No payment records.</td></tr>'
                    );

                    var cats = rep.category_breakdown || [];
                    $("#adminReportCategoriesTbody").html(
                        cats.length ? cats.map(function (c) {
                            return '<tr><td><strong>' + esc(c.name) + '</strong></td><td>' + esc(c.total_items) + '</td><td>' + esc(c.available_items) + '</td></tr>';
                        }).join("") : '<tr><td colspan="3" class="text-muted text-center py-3">No categories yet.</td></tr>'
                    );
                } else {
                    $("#repOverviewSection").hide();
                    $("#repDetailSection").show();
                    renderReportDetailSection(admRepType, rep.report_section);
                }
            })
            .catch(function (err) {
                showToast((err && err.message) || "Unable to load reports.");
            });
    }

    function renderAdminPortal() {
        if (!$("#adminDashboard").length) {
            return;
        }

        if ($("#statTodayRevenue").length || $("#adminRecentOrdersTbody").length) {
            loadAdminDashboardPortal();
        }

        if ($("#adminFeedbackTbody").length) {
            loadAdminFeedbackPortal();
        }

        if ($("#adminReservationsTbody").length || $("#adminBookingsTbody").length) {
            loadAdminBookingsPortal();
        }

        if ($("#adminOrdersTbody").length) {
            loadAdminOrdersPortal();
        }

        if ($("#adminPaymentsTbody").length) {
            loadAdminPaymentsPortal();
        }

        if ($("#adminMenuTbody").length) {
            loadAdminMenuPortal();
        }

        if ($("#adminMarkupRulesTbody").length) {
            loadAdminMarkupsPortal();
        }

        if ($("#adminCouponsTbody").length) {
            loadAdminCouponsPortal();
        }

        if ($("#adminUsersTbody").length) {
            loadAdminCustomersPortal(1);
        }

        if ($("#adminReportPaymentsTbody").length) {
            loadAdminReportsPortal();
        }
    }

    function loadAdminMarkupsPortal() {
        Promise.all([
            apiRequest("GET", "/api/v1/admin/markups/"),
            apiRequest("GET", "/api/v1/admin/menu/categories/"),
            apiRequest("GET", "/api/v1/admin/menu/items/")
        ]).then(function (res) {
            var data = res[0] || {};
            var cats = res[1] || [];
            var items = res[2] || [];
            var rules = data.rules || [];
            var preview = data.item_pricing_preview || [];

            if ($("#mkCategory").length) {
                $("#mkCategory").html(cats.map(function (c) {
                    return '<option value="' + c.id + '">' + esc(c.name) + '</option>';
                }).join(""));
            }
            if ($("#mkItem").length) {
                $("#mkItem").html(items.map(function (it) {
                    return '<option value="' + it.id + '">' + esc(it.name) + ' (' + formatINR(it.price) + ')</option>';
                }).join(""));
            }

            $("#adminMarkupRulesTbody").html(
                rules.length ? rules.map(function (r) {
                    var targetTxt = r.scope === "GLOBAL" ? "All Items" : (r.scope === "CATEGORY" ? r.category_name : r.menu_item_name);
                    var badge = r.is_active ? '<span class="status_badge is-confirmed">Active</span>' : '<span class="status_badge is-cancelled">Inactive</span>';
                    var toggleLabel = r.is_active ? "Deactivate" : "Activate";
                    return '<tr>' +
                        '<td><strong>' + esc(r.name) + '</strong></td>' +
                        '<td>' + esc(r.scope) + '</td>' +
                        '<td>' + esc(targetTxt || "-") + '</td>' +
                        '<td>+' + esc(r.percentage) + '%</td>' +
                        '<td>' + badge + '</td>' +
                        '<td>' +
                        '  <button type="button" class="admin_action_btn" data-toggle-mk-id="' + r.id + '" data-mk-active="' + (!r.is_active) + '">' + toggleLabel + '</button> ' +
                        '  <button type="button" class="admin_action_btn" data-delete-mk-id="' + r.id + '">Delete</button>' +
                        '</td>' +
                        '</tr>';
                }).join("") : '<tr><td colspan="6" class="text-muted text-center py-3">No markup rules configured yet.</td></tr>'
            );

            $("#adminMarkupPreviewTbody").html(
                preview.length ? preview.map(function (p) {
                    var scopeTxt = p.markup_scope === "NONE" ? "None" : (p.markup_scope + " (+" + p.markup_percentage + "%)");
                    return '<tr>' +
                        '<td>' + esc(p.item_code) + '</td>' +
                        '<td><strong>' + esc(p.name) + '</strong></td>' +
                        '<td>' + esc(p.category_name) + '</td>' +
                        '<td>' + formatINR(p.base_price) + '</td>' +
                        '<td>' + esc(scopeTxt) + '</td>' +
                        '<td>' + formatINR(p.markup_amount) + '</td>' +
                        '<td><strong>' + formatINR(p.selling_price) + '</strong></td>' +
                        '</tr>';
                }).join("") : '<tr><td colspan="7" class="text-muted text-center py-3">No menu items found.</td></tr>'
            );
        }).catch(function () {});
    }

    function loadAdminCouponsPortal() {
        Promise.all([
            apiRequest("GET", "/api/v1/admin/coupons/"),
            apiRequest("GET", "/api/v1/admin/menu/categories/"),
            apiRequest("GET", "/api/v1/admin/menu/items/")
        ]).then(function (res) {
            var coupons = res[0] || [];
            var cats = res[1] || [];
            var items = res[2] || [];

            if ($("#cpCategories").length) {
                $("#cpCategories").html(cats.map(function (c) {
                    return '<option value="' + c.id + '">' + esc(c.name) + '</option>';
                }).join(""));
            }
            if ($("#cpItems").length) {
                $("#cpItems").html(items.map(function (it) {
                    return '<option value="' + it.id + '">' + esc(it.name) + '</option>';
                }).join(""));
            }

            $("#adminCouponsTbody").html(
                coupons.length ? coupons.map(function (cp) {
                    var discTxt = cp.discount_type === "PERCENT" ? (cp.discount_value + "%") : formatINR(cp.discount_value);
                    var minMax = "Min " + formatINR(cp.min_order_amount) + (cp.max_discount_amount ? " / Max " + formatINR(cp.max_discount_amount) : "");
                    var validity = (cp.valid_from || "").slice(0, 10) + " → " + (cp.valid_until || "").slice(0, 10);
                    var used = cp.redemptions_count + (cp.total_usage_limit ? " / " + cp.total_usage_limit : "");
                    var badge = cp.is_active ? '<span class="status_badge is-confirmed">Active</span>' : '<span class="status_badge is-cancelled">Inactive</span>';
                    var toggleLabel = cp.is_active ? "Deactivate" : "Activate";
                    return '<tr>' +
                        '<td><strong>' + esc(cp.code) + '</strong></td>' +
                        '<td>' + esc(discTxt) + '</td>' +
                        '<td>' + esc(cp.scope) + '</td>' +
                        '<td>' + esc(minMax) + '</td>' +
                        '<td>' + esc(validity) + '</td>' +
                        '<td>' + esc(used) + '</td>' +
                        '<td>' + badge + '</td>' +
                        '<td>' +
                        '  <button type="button" class="admin_action_btn" data-toggle-cp-id="' + cp.id + '" data-cp-active="' + (!cp.is_active) + '">' + toggleLabel + '</button> ' +
                        '  <button type="button" class="admin_action_btn" data-delete-cp-id="' + cp.id + '">Delete</button>' +
                        '</td>' +
                        '</tr>';
                }).join("") : '<tr><td colspan="8" class="text-muted text-center py-3">No coupons configured yet.</td></tr>'
            );
        }).catch(function () {});
    }

    function orderWaitMinutes(createdIso) {
        if (!createdIso) { return 0; }
        var ts = Date.parse(createdIso);
        if (isNaN(ts)) { return 0; }
        return Math.max(0, Math.floor((Date.now() - ts) / 60000));
    }

    function fastOrderActionsHtml(ord) {
        if (ord.order_status === "PREPARING") {
            return '' +
                '<div class="admin_fast_actions">' +
                '  <button type="button" class="admin_action_btn" data-order-action="' + ord.id + '" data-next-status="READY">Mark Ready</button>' +
                '  <button type="button" class="admin_action_btn" data-order-action="' + ord.id + '" data-next-status="COMPLETED">Complete</button>' +
                '  <button type="button" class="admin_action_btn" data-order-action="' + ord.id + '" data-next-status="CANCELLED">Cancel</button>' +
                '</div>';
        }
        if (ord.order_status === "READY") {
            return '' +
                '<div class="admin_fast_actions">' +
                '  <button type="button" class="admin_action_btn" data-order-action="' + ord.id + '" data-next-status="COMPLETED">Complete</button>' +
                '  <button type="button" class="admin_action_btn" data-order-action="' + ord.id + '" data-next-status="CANCELLED">Cancel</button>' +
                '</div>';
        }
        return '<span class="text-muted" style="font-size:12px;">Closed</span>';
    }

    function loadAdminOrdersPortal() {
        fetch("/api/v1/admin/orders/", { credentials: "same-origin" })
            .then(function (r) {
                if (!r.ok) { throw new Error("Failed to load orders"); }
                return r.json();
            })
            .then(function (orders) {
                var thresholdMins = Number($("#adminWaitThreshold").val() || 15);

                if ($("#adminRecentOrdersTbody").length) {
                    $("#adminRecentOrdersTbody").html(
                        orders.length ? orders.slice(0, 5).map(function (ord) {
                            return '' +
                                '<tr>' +
                                '  <td><strong>' + esc(ord.order_number) + '</strong></td>' +
                                '  <td>' + esc(ord.customer_name) + '</td>' +
                                '  <td>' + formatINR(ord.total_amount) + '</td>' +
                                '  <td><span class="status_badge ' + statusClass(ord.order_status) + '">' + esc(ord.order_status) + '</span></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="4" class="text-muted text-center py-3">No orders yet.</td></tr>'
                    );
                }

                if ($("#adminOrderQueueGroups").length) {
                    var statuses = ["PREPARING", "READY", "COMPLETED", "CANCELLED"];
                    var labels = { PREPARING: "Preparing", READY: "Ready", COMPLETED: "Completed", CANCELLED: "Cancelled" };
                    var colsHtml = statuses.map(function (st) {
                        var list = orders.filter(function (o) { return o.order_status === st; });
                        var cardsHtml = list.slice(0, 8).map(function (ord) {
                            var waitMins = orderWaitMinutes(ord.created_at);
                            var isActiveWait = (st === "PREPARING" || st === "READY");
                            var isOverdue = isActiveWait && waitMins >= thresholdMins;
                            var waitHtml = isActiveWait
                                ? '<span class="wait_badge ' + (isOverdue ? 'is-overdue' : '') + '">' + waitMins + 'm waiting</span>'
                                : '';
                            return '' +
                                '<div class="admin_queue_card ' + (isOverdue ? 'is-long-wait' : '') + '">' +
                                '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                                '    <strong>' + esc(ord.order_number) + '</strong>' +
                                waitHtml +
                                '  </div>' +
                                '  <div class="text-muted mb-2" style="font-size:11.5px;">' + esc(ord.customer_name) + ' &middot; ' + esc(ord.table_label || "Counter") + ' &middot; ' + formatINR(ord.total_amount) + '</div>' +
                                fastOrderActionsHtml(ord) +
                                '</div>';
                        }).join("");
                        return '' +
                            '<div class="admin_queue_col">' +
                            '  <div class="admin_queue_col_head"><span>' + labels[st] + '</span><span>' + list.length + '</span></div>' +
                            (cardsHtml || '<p class="text-muted mb-0" style="font-size:12px;">No orders</p>') +
                            '</div>';
                    }).join("");
                    $("#adminOrderQueueGroups").html(colsHtml);
                }

                if ($("#adminOrdersTbody").length) {
                    $("#adminOrdersTbody").html(
                        orders.length ? orders.map(function (ord) {
                            var itemsTxt = (ord.items || []).map(function (it) { return it.quantity + "x " + it.item_name_snapshot; }).join(", ");
                            var pay = (ord.payments && ord.payments[0]) || {};
                            var serviceTxt = ord.table_label || "Counter Pickup";
                            var waitMins = orderWaitMinutes(ord.created_at);
                            var isActiveWait = (ord.order_status === "PREPARING" || ord.order_status === "READY");
                            var isOverdue = isActiveWait && waitMins >= thresholdMins;
                            var waitCell = isActiveWait
                                ? '<span class="wait_badge ' + (isOverdue ? 'is-overdue' : '') + '">' + waitMins + ' min</span>'
                                : '<span class="text-muted" style="font-size:12px;">&mdash;</span>';
                            return '' +
                                '<tr class="' + (isOverdue ? 'is-long-wait' : '') + '">' +
                                '  <td><strong>' + esc(ord.order_number) + '</strong></td>' +
                                '  <td>' + esc(ord.customer_name) + '<br><small class="text-muted">' + esc(serviceTxt) + '</small></td>' +
                                '  <td>' + esc(itemsTxt) + '</td>' +
                                '  <td>' + formatINR(ord.total_amount) + '</td>' +
                                '  <td>' + waitCell + '</td>' +
                                '  <td>' + esc(pay.payment_method || "-") + ' (' + esc(pay.payment_status || "") + ')</td>' +
                                '  <td><span class="status_badge ' + statusClass(ord.order_status) + '">' + esc(ord.order_status) + '</span></td>' +
                                '  <td>' + fastOrderActionsHtml(ord) + '</td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="8" class="text-muted text-center py-3">No orders yet.</td></tr>'
                    );
                }

                if ($("#adminReportPaymentsTbody").length) {
                    var payMap = {};
                    orders.forEach(function (ord) {
                        var pay = (ord.payments && ord.payments[0]) || {};
                        var m = pay.payment_method || "UNKNOWN";
                        if (!payMap[m]) { payMap[m] = { count: 0, total: 0 }; }
                        payMap[m].count += 1;
                        payMap[m].total += Number(ord.total_amount || 0);
                    });
                    var payKeys = Object.keys(payMap);
                    $("#adminReportPaymentsTbody").html(
                        payKeys.length ? payKeys.map(function (k) {
                            return '<tr><td><strong>' + esc(k) + '</strong></td><td>' + payMap[k].count + '</td><td>' + formatINR(payMap[k].total) + '</td></tr>';
                        }).join("") : '<tr><td colspan="3" class="text-muted text-center py-3">No order data yet.</td></tr>'
                    );
                }
            })
            .catch(function () {
                if ($("#adminOrdersTbody").length) {
                    $("#adminOrdersTbody").html('<tr><td colspan="7" class="text-muted text-center py-3">Unable to load orders.</td></tr>');
                }
            });
    }

    function loadAdminPaymentsPortal() {
        var $tbody = $("#adminPaymentsTbody");
        if (!$tbody.length) { return; }
        fetch("/api/v1/admin/payments/", { credentials: "same-origin" })
            .then(function (r) {
                if (!r.ok) { throw new Error("Failed to load payments"); }
                return r.json();
            })
            .then(function (payments) {
                $tbody.html(
                    payments.length ? payments.map(function (p) {
                        var actionCell = p.payment_status === "PENDING"
                            ? '<button type="button" class="admin_action_btn" data-confirm-payment-id="' + p.id + '">Confirm Paid</button>'
                            : '<span class="status_badge ' + statusClass(p.payment_status) + '">' + esc(p.payment_status) + '</span>';
                        return '' +
                            '<tr>' +
                            '  <td><strong>' + esc(p.order_number) + '</strong></td>' +
                            '  <td>' + esc(p.customer_name) + '</td>' +
                            '  <td>' + esc(p.payment_method) + '</td>' +
                            '  <td>' + esc(p.masked_details || "-") + '</td>' +
                            '  <td>' + formatINR(p.amount) + '</td>' +
                            '  <td>' + actionCell + '</td>' +
                            '</tr>';
                    }).join("") : '<tr><td colspan="6" class="text-muted text-center py-3">No payment records yet.</td></tr>'
                );
            })
            .catch(function () {
                $tbody.html('<tr><td colspan="6" class="text-muted text-center py-3">Unable to load payments.</td></tr>');
            });
    }

    function loadAdminMenuPortal() {
        var $tbody = $("#adminMenuTbody");
        if (!$tbody.length) {
            return;
        }
        $tbody.html('<tr><td colspan="6" class="text-muted text-center py-3">Loading menu items...</td></tr>');
        Promise.all([
            fetch("/api/v1/admin/menu/categories/", { credentials: "same-origin" }).then(function (r) {
                if (!r.ok) { throw new Error("Failed to load categories"); }
                return r.json();
            }),
            fetch("/api/v1/admin/menu/items/", { credentials: "same-origin" }).then(function (r) {
                if (!r.ok) { throw new Error("Failed to load items"); }
                return r.json();
            })
        ])
            .then(function (results) {
                var categories = results[0] || [];
                var items = results[1] || [];

                var $catSelect = $("#admItemCat");
                if ($catSelect.length) {
                    $catSelect.html(
                        categories.filter(function (c) { return c.is_active; }).map(function (c) {
                            return '<option value="' + c.id + '">' + esc(c.name) + '</option>';
                        }).join("")
                    );
                }

                var $catTbody = $("#adminCategoriesTbody");
                if ($catTbody.length) {
                    $catTbody.html(
                        categories.length ? categories.map(function (c) {
                            return '' +
                                '<tr>' +
                                '  <td><strong>' + esc(c.name) + '</strong></td>' +
                                '  <td>' + esc(c.slug) + '</td>' +
                                '  <td>' + esc(c.display_order) + '</td>' +
                                '  <td><span class="status_badge ' + (c.is_active ? "is-confirmed" : "is-cancelled") + '">' + (c.is_active ? "Active" : "Inactive") + '</span></td>' +
                                '  <td><button type="button" class="admin_action_btn" data-toggle-cat-id="' + c.id + '" data-cat-active="' + (c.is_active ? "true" : "false") + '">' + (c.is_active ? "Deactivate" : "Activate") + '</button></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="5" class="text-muted text-center py-3">No categories found.</td></tr>'
                    );
                }

                $tbody.html(
                    items.length ? items.map(function (it) {
                        var hasCloud = Boolean(it.cloudinary_url);
                        var removeBtn = hasCloud
                            ? '<button type="button" class="admin_action_btn" data-remove-img-id="' + it.id + '">Remove</button>'
                            : '';
                        return '' +
                            '<tr>' +
                            '  <td>' + esc(it.item_code) + '</td>' +
                            '  <td>' +
                            '    <div class="d-flex align-items-center" style="gap:6px;">' +
                            '      <img src="' + esc(it.image_url) + '" alt="' + esc(it.name) + '" loading="lazy" style="width:44px;height:44px;object-fit:cover;border-radius:8px;border:1px solid #d7cec4;">' +
                            '      <input type="file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp" class="d-none" data-upload-img-input="' + it.id + '">' +
                            '      <button type="button" class="admin_action_btn mb-0" data-upload-img-btn="' + it.id + '">' + (hasCloud ? "Replace" : "Upload") + '</button>' +
                            removeBtn +
                            '    </div>' +
                            '  </td>' +
                            '  <td><strong>' + esc(it.name) + '</strong></td>' +
                            '  <td>' + esc(it.category_name) + '</td>' +
                            '  <td>' +
                            '    <div class="d-inline-flex align-items-center" style="gap:4px;">' +
                            '      <input type="number" step="0.01" min="1" class="form-control form-control-sm" style="width:90px;" value="' + esc(it.price) + '" data-price-input="' + it.id + '" aria-label="Price for ' + esc(it.name) + '">' +
                            '      <button type="button" class="admin_action_btn mb-0" data-save-price-id="' + it.id + '">Save</button>' +
                            '    </div>' +
                            '  </td>' +
                            '  <td><span class="status_badge ' + (it.is_available ? "is-confirmed" : "is-cancelled") + '">' + (it.is_available ? "Available" : "Sold Out") + '</span></td>' +
                            '  <td>' +
                            '    <button type="button" class="admin_action_btn" data-toggle-menu-id="' + it.id + '" data-menu-avail="' + (it.is_available ? "true" : "false") + '">' + (it.is_available ? "Mark Sold Out" : "Mark Available") + '</button>' +
                            '    <button type="button" class="admin_action_btn" data-delete-menu-id="' + it.id + '">Delete</button>' +
                            '  </td>' +
                            '</tr>';
                    }).join("") : '<tr><td colspan="7" class="text-muted text-center py-3">No menu items found.</td></tr>'
                );
            })
            .catch(function () {
                $tbody.html('<tr><td colspan="6" class="text-muted text-center py-3">Unable to load menu items from server.</td></tr>');
            });
    }

    // Boot
    $(document).ready(function () {
        var displayYear = document.querySelector("#displayYear");
        if (displayYear) {
            displayYear.innerHTML = new Date().getFullYear();
        }

        var isAdminPage = Boolean($("#adminDashboard").length || $("#adminLoginForm").length);
        ensureCsrfCookie();
        renderAdminPortal();

        if (!isAdminPage) {
            injectSharedModals();
            updateCartBadge();
            loadPublicMenu();
            fetchTables();
            fetchEventPackages();
            fetchPublicFeedback().then(renderFeedbackList);
            fetchCurrentUser().then(function () {
                if (currentUser && $("#bookName").length) {
                    $("#bookName").val(currentUser.full_name || "");
                    $("#bookPhone").val(currentUser.phone_no || "");
                    $("#bookEmail").val(currentUser.email || "");
                }
                return Promise.all([
                    fetchCart(),
                    fetchCustomerOrders(),
                    fetchCustomerBookings(),
                    fetchCustomerNotifications(),
                    fetchCustomerFeedbackData(),
                    fetchMyTable()
                ]);
            }).then(function () {
                renderSavedBookings();
                renderFeedbackList();
                if (pendingSessionQrToken) {
                    if (currentUser) {
                        performSessionQrJoin(pendingSessionQrToken);
                    } else {
                        pendingAuthAction = { type: "session_join", sessionQr: pendingSessionQrToken };
                        activeAccountTab = "login";
                        renderAccountModal();
                        openOverlay("#bbAccountOverlay");
                        showToast("Sign in to link your account to this table.");
                    }
                } else if (pendingQrToken) {
                    apiRequest("GET", "/api/v1/floor/identify/?table_qr=" + encodeURIComponent(pendingQrToken))
                        .then(function (tbl) {
                            if (window.history && window.history.replaceState) {
                                window.history.replaceState({}, document.title, window.location.pathname);
                            }
                            showToast(tbl.table_label + " (" + tbl.floor_status + ") — scan your active dining session QR from staff or select a table at checkout.");
                        })
                        .catch(function () {});
                }
            });
        }

        if (typeof $.fn.niceSelect === "function" && $("select.nice-select").length) {
            $("select.nice-select").niceSelect();
        }

        // Open Cart Drawer
        $(document).on("click", ".js-open-cart", function (e) {
            e.preventDefault();
            fetchCart().then(function () {
                renderCart();
                openOverlay("#bbCartOverlay");
            });
        });

        // Open My Activity Drawer
        $(document).on("click", ".js-open-activity", function (e) {
            e.preventDefault();
            fetchCurrentUser().then(function () {
                return Promise.all([
                    fetchCustomerOrders(),
                    fetchCustomerBookings(),
                    fetchMyTable()
                ]);
            }).then(function () {
                renderActivityDrawer();
                openOverlay("#bbActivityOverlay");
            });
        });

        // Open Notifications Drawer (auto-marks unread as read while keeping full history)
        $(document).on("click", ".js-open-notifications", function (e) {
            e.preventDefault();
            fetchCurrentUser().then(function () {
                return fetchCustomerNotifications();
            }).then(function () {
                renderNotificationsDrawer();
                openOverlay("#bbNotificationsOverlay");
                if (currentUser && customerUnreadCount > 0) {
                    customerUnreadCount = 0;
                    updateCustomerNotifBadge();
                    apiRequest("POST", "/api/v1/notifications/read-all/")
                        .then(function () { return fetchCustomerNotifications(); })
                        .then(function () { renderNotificationsDrawer(); })
                        .catch(function () {});
                }
            });
        });

        $(document).on("click", "[data-act-tab]", function () {
            activeActivityTab = $(this).attr("data-act-tab") || "orders";
            if (activeActivityTab === "table" && currentUser) {
                fetchMyTable().then(renderActivityDrawer);
            } else {
                renderActivityDrawer();
            }
        });

        $(document).on("click", "[data-notif-goto]", function (e) {
            e.stopPropagation();
            activeActivityTab = $(this).attr("data-notif-goto") || "orders";
            renderActivityDrawer();
            openOverlay("#bbActivityOverlay");
        });

        $(document).on("click", "[data-dismiss-notif]", function (e) {
            e.stopPropagation();
            var id = $(this).attr("data-dismiss-notif");
            if (!id) { return; }
            apiRequest("DELETE", "/api/v1/notifications/" + id + "/read/")
                .then(function (data) {
                    customerNotifications = customerNotifications.filter(function (item) {
                        return String(item.id) !== String(id);
                    });
                    customerUnreadCount = Number((data && data.unread_count) || 0);
                    updateCustomerNotifBadge();
                    renderNotificationsDrawer();
                    showToast("Notification removed.");
                })
                .catch(function (err) {
                    showToast(err.message || "Could not remove notification.");
                });
        });

        // Show / Hide Password toggle
        $(document).on("click", ".js-toggle-password", function () {
            var $btn = $(this);
            var $inp = $($btn.attr("data-target"));
            if (!$inp.length) { return; }
            var show = $inp.attr("type") === "password";
            $inp.attr("type", show ? "text" : "password");
            $btn.attr("aria-label", show ? "Hide password" : "Show password");
            $btn.find("i").toggleClass("fa-eye", !show).toggleClass("fa-eye-slash", show);
        });

        // Toggle Change Password form inside Account Modal
        $(document).on("click", "#bbTogglePwBtn", function () {
            var $form = $("#bbPasswordForm");
            var open = $form.is(":visible");
            $form.slideToggle(160);
            $(this).attr("aria-expanded", !open ? "true" : "false");
        });

        // Reorder from past/current order (never auto-charges)
        $(document).on("click", "[data-reorder-order]", function () {
            var $btn = $(this);
            var id = $btn.attr("data-reorder-order");
            $btn.prop("disabled", true).text("Adding...");
            apiRequest("POST", "/api/v1/orders/" + id + "/reorder/")
                .then(function (res) {
                    currentCart = res.cart || currentCart;
                    updateCartBadge();
                    renderCart();
                    openOverlay("#bbCartOverlay");
                    var msg = res.detail || "Items added to cart.";
                    if (res.skipped_items && res.skipped_items.length) {
                        msg += " Skipped sold-out: " + res.skipped_items.map(function (s) { return s.name; }).join(", ") + ".";
                    }
                    if (res.price_changed) {
                        msg += " Note: current menu prices applied.";
                    }
                    showToast(msg);
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Reorder");
                    showToast(err.message);
                });
        });

        // Open Account Modal
        $(document).on("click", ".js-open-account", function (e) {
            e.preventDefault();
            fetchCurrentUser().then(function () {
                activeAccountTab = currentUser ? "profile" : "login";
                renderAccountModal();
                openOverlay("#bbAccountOverlay");
            });
        });

        // Auto-open Reset Password modal if ?reset_token= is in URL
        try {
            var urlParams = new URLSearchParams(window.location.search);
            var urlResetToken = urlParams.get("reset_token");
            if (urlResetToken) {
                pendingResetToken = urlResetToken;
                activeAccountTab = "reset_confirm";
                renderAccountModal();
                openOverlay("#bbAccountOverlay");
            }
        } catch (err) {}

        // Close overlays
        $(document).on("click", "[data-bb-close]", closeOverlays);
        $(document).on("click", ".bb_overlay", function (e) {
            if (e.target === this) {
                closeOverlays();
            }
        });
        $(document).on("keydown", function (e) {
            if (e.key === "Escape") {
                closeOverlays();
            }
        });

        // Add to cart button on menu cards (backed by /api/v1/cart/)
        $(document).on("click", ".menu_demo_btn", function (e) {
            e.preventDefault();
            var $btn = $(this);
            if ($btn.attr("aria-disabled") === "true") {
                showToast("This item is currently marked sold out.");
                return;
            }
            var itemId = $btn.attr("data-item-id");
            var name = $btn.attr("data-item") || $.trim($btn.closest(".box").find("h5").text());
            var priceAttr = $btn.attr("data-price") || "";
            var priceNum = Number(String(priceAttr).replace(/[^\d.]/g, "")) || 0;
            addToCart(itemId, name, priceNum);
        });

        // Order button on menu cards: proceed directly to checkout/payment without adding to cart
        $(document).on("click", ".menu_buy_btn", function (e) {
            e.preventDefault();
            var $btn = $(this);
            if ($btn.attr("aria-disabled") === "true") {
                showToast("This item is currently marked sold out.");
                return;
            }
            var itemId = $btn.attr("data-item-id");
            var name = $btn.attr("data-item") || $.trim($btn.closest(".box").find("h5").text());
            var priceAttr = $btn.attr("data-price") || "";
            var priceNum = Number(String(priceAttr).replace(/[^\d.]/g, "")) || 0;
            if (!currentUser) {
                pendingAuthAction = {
                    type: "buy_now",
                    menuItemId: Number(itemId),
                    name: name,
                    price: priceNum
                };
                activeAccountTab = "login";
                renderAccountModal();
                openOverlay("#bbAccountOverlay");
                showToast("Please sign in to continue.");
                return;
            }
            directCheckoutItem = {
                menu_item_id: Number(itemId),
                name: name,
                unit_price: priceNum,
                quantity: 1
            };
            openCheckoutModal();
        });

        // Cart quantity / remove / clear (MySQL /api/v1/cart/)
        $(document).on("click", "[data-qty-id]", function () {
            var id = $(this).attr("data-qty-id");
            var nextQty = Number($(this).attr("data-qty-next"));
            apiRequest("PATCH", "/api/v1/cart/items/" + id + "/", { quantity: nextQty })
                .then(function (cartData) {
                    currentCart = cartData;
                    updateCartBadge();
                    renderCart();
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-remove-id]", function () {
            var id = $(this).attr("data-remove-id");
            apiRequest("DELETE", "/api/v1/cart/items/" + id + "/")
                .then(function (cartData) {
                    currentCart = cartData;
                    updateCartBadge();
                    renderCart();
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "#bbClearCartBtn", function () {
            apiRequest("DELETE", "/api/v1/cart/")
                .then(function (cartData) {
                    currentCart = cartData;
                    updateCartBadge();
                    renderCart();
                })
                .catch(function (err) { showToast(err.message); });
        });

        // Open Checkout & Payment modal directly
        var appliedCouponCode = "";
        var appliedCouponDiscount = "0.00";

        function refreshCheckoutSummary() {
            var items = directCheckoutItem
                ? [{ quantity: directCheckoutItem.quantity, name: directCheckoutItem.name }]
                : ((currentCart && currentCart.items) || []);
            var subtotal = directCheckoutItem
                ? (Number(directCheckoutItem.unit_price || 0) * Number(directCheckoutItem.quantity || 1))
                : Number(currentCart.subtotal_amount || 0);
            var discount = Number(appliedCouponDiscount || 0);
            var finalTotal = Math.max(0, subtotal - discount);
            var discLine = appliedCouponCode
                ? "<br><span style='color:#2c4c1e;'>Coupon (" + esc(appliedCouponCode) + "): -" + formatINR(discount) + "</span>"
                : "";
            $("#bbCheckoutSummary").html(
                "<strong>Order Summary:</strong> " +
                items.map(function (i) { return esc(i.quantity + "x " + i.name); }).join(", ") +
                "<br>Subtotal: " + formatINR(subtotal) +
                discLine +
                "<br><strong>Total Payable: " + formatINR(finalTotal) + "</strong>"
            );
            $("#coCashAmount").text(formatINR(finalTotal));
        }

        function loadEligibleCoupons() {
            var $list = $("#bbEligibleCouponsList");
            if (!$list.length || !currentUser) { return; }
            $list.html('<span class="text-muted" style="font-size:12px;">Checking available coupons...</span>');
            var eligUrl = "/api/v1/coupons/eligible/";
            if (directCheckoutItem) {
                eligUrl += "?direct_item_id=" + encodeURIComponent(directCheckoutItem.menu_item_id) + "&direct_qty=" + encodeURIComponent(directCheckoutItem.quantity || 1);
            }
            apiRequest("GET", eligUrl)
                .then(function (data) {
                    var rows = (data && data.results) || [];
                    if (!rows.length) {
                        $list.empty();
                        return;
                    }
                    $list.html(rows.map(function (c) {
                        var discTxt = c.discount_type === "PERCENT" ? (c.discount_value + "% OFF") : (formatINR(c.discount_value) + " OFF");
                        var expTxt = (c.valid_until || "").slice(0, 10);
                        var btnHtml = c.eligible
                            ? '<button type="button" class="admin_action_btn" data-pick-coupon="' + esc(c.code) + '">Apply</button>'
                            : '<span class="text-muted" style="font-size:11px;">Not eligible</span>';
                        return '' +
                            '<div class="bb_coupon_chip ' + (c.eligible ? '' : 'is-ineligible') + '">' +
                            '  <div>' +
                            '    <strong>' + esc(c.code) + '</strong> &middot; ' + esc(discTxt) + ' <small class="text-muted">(Min ' + formatINR(c.min_order_amount) + ' &middot; Exp ' + esc(expTxt) + ')</small>' +
                            '    <div class="text-muted" style="font-size:11.5px;">' + esc(c.reason) + '</div>' +
                            '  </div>' +
                            btnHtml +
                            '</div>';
                    }).join(""));
                })
                .catch(function () { $list.empty(); });
        }

        function openCheckoutModal() {
            var items = directCheckoutItem
                ? [directCheckoutItem]
                : ((currentCart && currentCart.items) || []);
            if (!items.length) { return; }
            appliedCouponCode = "";
            appliedCouponDiscount = "0.00";
            checkoutOrderCreatedForHold = false;
            $("#coCouponInput").val("");
            $("#coRemoveCouponBtn").hide();
            $("#coCouponFeedback").removeClass("is-success is-error").text("");
            $("#coName").val(currentUser ? currentUser.full_name : "");
            $("#coPhone").val(currentUser ? (currentUser.phone_no || "") : "");
            $("#bbCheckoutFeedback").removeClass("is-success is-error").text("");
            checkoutServiceType = "DINE_IN";
            $("[data-co-service]").removeClass("is-active");
            $('[data-co-service="DINE_IN"]').addClass("is-active");
            $("#bbCoTableSection").show();
            refreshCheckoutSummary();
            loadEligibleCoupons();
            $("#coMethod").trigger("change");
            openOverlay("#bbCheckoutOverlay");

            stopCheckoutTimers();
            fetchMyTable().then(function () {
                return fetchFloorAvailability(checkoutGuestCount);
            }).then(function () {
                renderCheckoutFloorGrid();
            });

            checkoutAvailabilityTimer = setInterval(function () {
                if (document.hidden || !$("#bbCheckoutOverlay").hasClass("is-open") || checkoutServiceType !== "DINE_IN") {
                    return;
                }
                fetchFloorAvailability(checkoutGuestCount).then(renderCheckoutFloorGrid);
            }, 5000);

            checkoutHoldTimer = setInterval(function () {
                if (document.hidden || !$("#bbCheckoutOverlay").hasClass("is-open")) {
                    return;
                }
                if (activeDiningSession && activeDiningSession.status === "HOLD") {
                    renderCheckoutHoldBar();
                }
            }, 1000);
        }

        $(document).on("click", "[data-co-service]", function () {
            checkoutServiceType = $(this).attr("data-co-service") || "DINE_IN";
            $("[data-co-service]").removeClass("is-active");
            $(this).addClass("is-active");
            if (checkoutServiceType === "COUNTER_PICKUP") {
                $("#bbCoTableSection").hide();
                $("#coTable").val("COUNTER_PICKUP");
            } else {
                $("#bbCoTableSection").show();
                fetchFloorAvailability(checkoutGuestCount).then(renderCheckoutFloorGrid);
            }
        });

        $(document).on("click", "[data-co-guests]", function () {
            checkoutGuestCount = Number($(this).attr("data-co-guests") || 2);
            $("[data-co-guests]").removeClass("is-active");
            $(this).addClass("is-active");
            if (!activeDiningSession) {
                checkoutSelectedTableId = null;
            }
            fetchFloorAvailability(checkoutGuestCount).then(renderCheckoutFloorGrid);
        });

        $(document).on("click", "[data-co-table-id]", function () {
            if ($(this).prop("disabled")) { return; }
            if (activeDiningSession && activeDiningSession.status === "HOLD") {
                showToast("Click Change Table first to switch from your held table.");
                return;
            }
            if (activeDiningSession && (activeDiningSession.status === "ACTIVE" || activeDiningSession.status === "DEPARTURE_REQUESTED")) {
                showToast("Your order is linked to your active table session.");
                return;
            }
            checkoutSelectedTableId = Number($(this).attr("data-co-table-id"));
            renderCheckoutFloorGrid();
        });

        $(document).on("click", "#bbConfirmTableHoldBtn", function () {
            var $btn = $(this);
            var $fb = $("#bbCheckoutFeedback");
            if (!checkoutSelectedTableId) {
                $fb.removeClass("is-success").addClass("is-error").text("Please select an available table first.");
                return;
            }
            $btn.prop("disabled", true).text("Reserving Table...");
            $fb.removeClass("is-success is-error").text("");
            apiRequest("POST", "/api/v1/floor/hold/", {
                table_id: checkoutSelectedTableId,
                guest_count: checkoutGuestCount
            }).then(function (sess) {
                activeDiningSession = sess;
                checkoutSelectedTableId = sess.table_id;
                showToast(sess.table_label + " held for 5 minutes.");
                return fetchFloorAvailability(checkoutGuestCount);
            }).then(function () {
                renderCheckoutFloorGrid();
            }).catch(function (err) {
                $fb.removeClass("is-success").addClass("is-error").text(err.message || "Could not hold table.");
                fetchFloorAvailability(checkoutGuestCount).then(renderCheckoutFloorGrid);
            }).finally(function () {
                $btn.prop("disabled", false).text("Confirm Table & Continue");
            });
        });

        $(document).on("click", "#bbReleaseTableHoldBtn", function () {
            if (!activeDiningSession || activeDiningSession.status !== "HOLD") { return; }
            var $btn = $(this);
            $btn.prop("disabled", true).text("Releasing...");
            apiRequest("POST", "/api/v1/floor/hold/release/", { dining_session_id: activeDiningSession.id })
                .then(function () {
                    activeDiningSession = null;
                    checkoutSelectedTableId = null;
                    showToast("Table hold released.");
                    return fetchFloorAvailability(checkoutGuestCount);
                })
                .then(renderCheckoutFloorGrid)
                .catch(function (err) {
                    showToast(err.message || "Unable to release table hold.");
                });
        });

        $(document).on("click", "#bbCoJoinWaitlistBtn", function () {
            var $btn = $(this);
            $btn.prop("disabled", true).text("Joining...");
            apiRequest("POST", "/api/v1/waitlist/", { guest_count: checkoutGuestCount })
                .then(function () {
                    showToast("Added to waiting list for " + checkoutGuestCount + " guests.");
                    return fetchMyTable();
                })
                .then(renderCheckoutFloorGrid)
                .catch(function (err) {
                    showToast(err.message || "Could not join waiting list.");
                })
                .finally(function () {
                    $btn.prop("disabled", false).text("Join Waiting List");
                });
        });

        $(document).on("click", "[data-cancel-waitlist]", function () {
            var wid = Number($(this).attr("data-cancel-waitlist"));
            apiRequest("POST", "/api/v1/waitlist/" + wid + "/cancel/", {})
                .then(function () {
                    showToast("Removed from waiting list.");
                    return fetchMyTable();
                })
                .then(function () {
                    if ($("#bbCheckoutOverlay").hasClass("is-open")) { renderCheckoutFloorGrid(); }
                    if ($("#bbActivityOverlay").hasClass("is-open")) { renderActivityDrawer(); }
                })
                .catch(function (err) { showToast(err.message || "Unable to cancel waitlist."); });
        });

        $(document).on("submit", "#bbQrJoinForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbQrJoinFeedback");
            var $btn = $("#bbQrJoinSubmitBtn");
            var pin = $.trim($("#bbQrPinInput").val());
            if (!/^\d{6}$/.test(pin)) {
                $fb.removeClass("is-success").addClass("is-error").text("Enter a valid 6-digit numeric PIN.");
                return;
            }
            if (!pendingQrToken) {
                $fb.removeClass("is-success").addClass("is-error").text("Missing table QR token.");
                return;
            }
            $btn.prop("disabled", true).text("Verifying...");
            apiRequest("POST", "/api/v1/floor/qr-join/", { qr_token: pendingQrToken, pin: pin })
                .then(function (sess) {
                    activeDiningSession = sess;
                    checkoutServiceType = "DINE_IN";
                    checkoutSelectedTableId = sess.table_id;
                    pendingQrToken = "";
                    if (window.history && window.history.replaceState) {
                        var cleanUrl = window.location.pathname;
                        window.history.replaceState({}, document.title, cleanUrl);
                    }
                    return fetchMyTable().then(function () {
                        closeOverlays();
                        activeActivityTab = "table";
                        renderActivityDrawer();
                        openOverlay("#bbActivityOverlay");
                        showToast("Checked in at " + sess.table_label + "!");
                    });
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message || "Invalid PIN or table session.");
                })
                .finally(function () {
                    $btn.prop("disabled", false).text("Verify Table PIN");
                });
        });

        $(document).on("click", "[data-table-svc]", function () {
            var reqType = $(this).attr("data-table-svc");
            var $btn = $(this);
            $btn.prop("disabled", true);
            apiRequest("POST", "/api/v1/my-table/service-request/", { request_type: reqType })
                .then(function () {
                    var msgMap = {
                        WATER: "Water request sent to staff.",
                        ASSISTANCE: "Staff assistance requested.",
                        DEPARTURE: "Departure requested. Staff will release your table shortly."
                    };
                    showToast(msgMap[reqType] || "Request sent.");
                    return fetchMyTable();
                })
                .then(renderActivityDrawer)
                .catch(function (err) {
                    showToast(err.message || "Could not send request.");
                })
                .finally(function () {
                    $btn.prop("disabled", false);
                });
        });

        $(document).on("click", "#bbMyTableShareBtn", function () {
            var url = $(this).attr("data-join-url") || "";
            if (!url) { return; }
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(url).then(function () {
                    showToast("Join Table link copied! Share with friends at your table.");
                }).catch(function () {
                    showToast("Join link: " + url);
                });
            } else {
                showToast("Join link: " + url);
            }
        });

        $(document).on("click", "#bbMyTableOrderMoreBtn", function () {
            closeOverlays();
            if ($("#menuGrid").length) {
                var el = document.getElementById("menu");
                if (el && el.scrollIntoView) { el.scrollIntoView({ behavior: "smooth" }); }
            } else {
                window.location.href = "/menu/";
            }
        });

        $(document).on("click", "[data-pick-coupon]", function () {
            var code = $(this).attr("data-pick-coupon");
            $("#coCouponInput").val(code);
            $("#coApplyCouponBtn").trigger("click");
        });

        $(document).on("click", "#coApplyCouponBtn", function () {
            var code = $.trim($("#coCouponInput").val()).toUpperCase();
            var $cfb = $("#coCouponFeedback");
            if (!code) {
                $cfb.removeClass("is-success").addClass("is-error").text("Enter a coupon code.");
                return;
            }
            var couponPayload = { coupon_code: code };
            if (directCheckoutItem) {
                couponPayload.direct_item_id = directCheckoutItem.menu_item_id;
                couponPayload.direct_qty = directCheckoutItem.quantity || 1;
            }
            apiRequest("POST", "/api/v1/coupons/apply/", couponPayload)
                .then(function (res) {
                    appliedCouponCode = res.coupon_code;
                    appliedCouponDiscount = res.discount_amount;
                    $("#coCouponInput").val(appliedCouponCode);
                    $("#coRemoveCouponBtn").show();
                    $cfb.removeClass("is-error").addClass("is-success").text(
                        "Coupon " + appliedCouponCode + " applied (-" + formatINR(appliedCouponDiscount) + ")."
                    );
                    refreshCheckoutSummary();
                    showToast("Coupon " + appliedCouponCode + " applied.");
                })
                .catch(function (err) {
                    appliedCouponCode = "";
                    appliedCouponDiscount = "0.00";
                    $("#coRemoveCouponBtn").hide();
                    $cfb.removeClass("is-success").addClass("is-error").text(err.message);
                    refreshCheckoutSummary();
                });
        });

        $(document).on("click", "#coRemoveCouponBtn", function () {
            appliedCouponCode = "";
            appliedCouponDiscount = "0.00";
            $("#coCouponInput").val("");
            $(this).hide();
            $("#coCouponFeedback").removeClass("is-success is-error").text("Coupon removed.");
            refreshCheckoutSummary();
            showToast("Coupon removed.");
        });

        // Proceed to Checkout modal (from Cart drawer)
        resumeCheckoutModal = openCheckoutModal;
        $(document).on("click", "#bbOpenCheckoutBtn", function () {
            directCheckoutItem = null;
            openCheckoutModal();
        });

        $(document).on("click", "#bbSuccessTrackBtn", function () {
            activeActivityTab = "orders";
            fetchCustomerOrders().then(function () {
                renderActivityDrawer();
                openOverlay("#bbActivityOverlay");
            });
        });

        // Switch dynamic payment gateway panels
        var selectedUpiApp = "Google Pay";
        $(document).on("change", "#coMethod", function () {
            var method = $(this).val();
            $(".payment_method_panel").removeClass("is-active");
            if (method === "UPI") {
                $("#payPanelUPI").addClass("is-active");
                $("#bbPaySubmitBtn").text("Pay with Razorpay");
            } else if (method === "Card") {
                $("#payPanelCard").addClass("is-active");
                $("#bbPaySubmitBtn").text("Pay with Razorpay");
            } else if (method === "Net Banking") {
                $("#payPanelNetBanking").addClass("is-active");
                $("#bbPaySubmitBtn").text("Pay with Razorpay");
            } else {
                $("#payPanelCash").addClass("is-active");
                $("#bbPaySubmitBtn").text("Place Cash Order");
            }
        });

        $(document).on("click", ".upi_chip", function () {
            $(".upi_chip").removeClass("is-active");
            $(this).addClass("is-active");
            selectedUpiApp = $(this).attr("data-upi-app") || "UPI";
        });

        // Auto-format demo card number (XXXX XXXX XXXX XXXX) & expiry (MM/YY)
        $(document).on("input", "#coCardNumber", function () {
            var digits = $(this).val().replace(/\D/g, "").slice(0, 16);
            $(this).val(digits.replace(/(\d{4})(?=\d)/g, "$1 "));
        });

        $(document).on("input", "#coCardExpiry", function () {
            var digits = $(this).val().replace(/\D/g, "").slice(0, 4);
            if (digits.length >= 3) {
                $(this).val(digits.slice(0, 2) + "/" + digits.slice(2));
            } else {
                $(this).val(digits);
            }
        });

        function launchRazorpayCheckout(orderId, orderNumber, totalAmount, $fb, onAfterUpdate) {
            return apiRequest("POST", "/api/v1/payments/razorpay/initiate/", { order_id: orderId })
                .then(function (initData) {
                    if (typeof window.Razorpay !== "function") {
                        if ($fb && $fb.length) {
                            $fb.removeClass("is-success").addClass("is-error").text(
                                "Razorpay Checkout script failed to load. You can retry payment from Account > Orders."
                            );
                        }
                        showToast("Razorpay Checkout script failed to load.");
                        return;
                    }

                    var paymentHandled = false;
                    var rzpOptions = {
                        key: initData.key_id,
                        amount: initData.amount_paise,
                        currency: initData.currency || "INR",
                        name: "Bloom & Bite Cafe",
                        description: "Order " + initData.order_number + " (Test Mode)",
                        order_id: initData.razorpay_order_id,
                        prefill: initData.prefill || {},
                        theme: { color: "#ffbe33" },
                        handler: function (rzpResp) {
                            paymentHandled = true;
                            if ($fb && $fb.length) {
                                $fb.removeClass("is-error").addClass("is-success").text("Verifying Razorpay payment signature...");
                            }
                            apiRequest("POST", "/api/v1/payments/razorpay/verify/", {
                                order_id: orderId,
                                razorpay_order_id: rzpResp.razorpay_order_id,
                                razorpay_payment_id: rzpResp.razorpay_payment_id,
                                razorpay_signature: rzpResp.razorpay_signature
                            })
                                .then(function (verifyResp) {
                                    fetchMyTable();
                                    fetchCustomerOrders().then(function () {
                                        if (typeof onAfterUpdate === "function") { onAfterUpdate(); }
                                    });
                                    if ($fb && $fb.length) {
                                        $fb.removeClass("is-error").addClass("is-success").html(
                                            "<strong>Payment Verified (" + esc(orderNumber) + ").</strong> " +
                                            "Txn Ref: " + esc(verifyResp.transaction_ref) + " &middot; Total " + formatINR(totalAmount) +
                                            ". Track it inside Account &gt; Orders."
                                        );
                                    }
                                    showOrderSuccessModal({
                                        orderNumber: orderNumber,
                                        statusLabel: "Payment Successful",
                                        subtitle: "Payment verified! Our kitchen is preparing your order.",
                                        totalLabel: formatINR(totalAmount),
                                        paymentLabel: "Razorpay Test Mode (Paid)",
                                        txnRef: verifyResp.transaction_ref
                                    });
                                })
                                .catch(function (verErr) {
                                    fetchCustomerOrders().then(function () {
                                        if (typeof onAfterUpdate === "function") { onAfterUpdate(); }
                                    });
                                    if ($fb && $fb.length) {
                                        $fb.removeClass("is-success").addClass("is-error").text(
                                            verErr.message || "Payment signature verification failed."
                                        );
                                    }
                                    showToast(verErr.message || "Payment verification failed.");
                                });
                        },
                        modal: {
                            ondismiss: function () {
                                if (paymentHandled) {
                                    return;
                                }
                                apiRequest("POST", "/api/v1/payments/razorpay/failure/", {
                                    order_id: orderId,
                                    razorpay_order_id: initData.razorpay_order_id,
                                    reason: "Payment cancelled by customer"
                                }).finally(function () {
                                    fetchCustomerOrders().then(function () {
                                        if (typeof onAfterUpdate === "function") { onAfterUpdate(); }
                                    });
                                    if ($fb && $fb.length) {
                                        $fb.removeClass("is-success").addClass("is-error").text(
                                            "Payment cancelled for order " + orderNumber + ". You can retry from Account > Orders."
                                        );
                                    }
                                    showToast("Payment cancelled for " + orderNumber + ".");
                                });
                            }
                        }
                    };

                    var rzp = new window.Razorpay(rzpOptions);
                    rzp.on("payment.failed", function (resp) {
                        paymentHandled = true;
                        var errObj = (resp && resp.error) || {};
                        var desc = errObj.description || "Payment failed";
                        var meta = [errObj.code, errObj.reason].filter(Boolean).join(" / ");
                        var reason = meta ? (desc + " (" + meta + ")") : desc;
                        apiRequest("POST", "/api/v1/payments/razorpay/failure/", {
                            order_id: orderId,
                            razorpay_order_id: initData.razorpay_order_id,
                            reason: reason
                        }).finally(function () {
                            fetchCustomerOrders().then(function () {
                                if (typeof onAfterUpdate === "function") { onAfterUpdate(); }
                            });
                            if ($fb && $fb.length) {
                                $fb.removeClass("is-success").addClass("is-error").text(
                                    "Razorpay payment failed for " + orderNumber + ": " + reason
                                );
                            }
                            showToast("Payment failed for " + orderNumber + ".");
                        });
                    });
                    rzp.open();
                });
        }

        $(document).on("click", "[data-retry-pay-order]", function () {
            var $btn = $(this);
            var orderId = Number($btn.attr("data-retry-pay-order"));
            var orderNum = $btn.attr("data-order-number") || ("#" + orderId);
            var totalAmt = $btn.attr("data-order-total") || "0";
            $btn.prop("disabled", true).text("Opening Razorpay...");
            launchRazorpayCheckout(orderId, orderNum, totalAmt, null, function () {
                if ($("#bbAccountOverlay").hasClass("is-open")) {
                    renderAccountModal();
                }
            }).catch(function (err) {
                $btn.prop("disabled", false).text("Pay with Razorpay");
                fetchCustomerOrders().then(function () {
                    if ($("#bbAccountOverlay").hasClass("is-open")) {
                        renderAccountModal();
                    }
                });
                showToast((err && err.message) || "Unable to open Razorpay Checkout.");
            });
        });

        // Checkout & Order submission (backed by MySQL POST /api/v1/orders/ + Razorpay Test Mode)
        $(document).on("submit", "#bbCheckoutForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbCheckoutFeedback");
            var $submitBtn = $("#bbPaySubmitBtn");
            if (!currentUser) {
                $fb.removeClass("is-success").addClass("is-error").text("Please sign in to place an order.");
                return;
            }
            var isCounter = checkoutServiceType === "COUNTER_PICKUP";
            if (!isCounter && !activeDiningSession) {
                $fb.removeClass("is-success").addClass("is-error").text("Please confirm your selected table to lock a 5-minute hold before paying.");
                return;
            }
            var tableVal = isCounter ? "COUNTER_PICKUP" : String(activeDiningSession.table_id);
            var method = $("#coMethod").val();
            var items = directCheckoutItem
                ? [directCheckoutItem]
                : ((currentCart && currentCart.items) || []);

            if (!items.length) {
                $fb.removeClass("is-success").addClass("is-error").text("Your cart is empty.");
                return;
            }

            var apiMethod = "UPI";
            var paymentDetail = "UPI (Razorpay Test Mode)";
            if (method === "UPI") {
                apiMethod = "UPI";
                paymentDetail = "UPI (Razorpay Test Mode)";
            } else if (method === "Card") {
                apiMethod = "CARD";
                paymentDetail = "Card (Razorpay Test Mode)";
            } else if (method === "Net Banking") {
                apiMethod = "NET_BANKING";
                paymentDetail = "Net Banking (Razorpay Test Mode)";
            } else {
                apiMethod = "CASH";
                var changeFor = $("#coCashChange").val() || "Exact Amount";
                paymentDetail = "Cash at Counter (" + changeFor + ")";
            }

            var isDirect = Boolean(directCheckoutItem);
            var payload = {
                service_type: isCounter ? "COUNTER_PICKUP" : "DINE_IN",
                table_id: isCounter ? null : Number(tableVal),
                dining_session_id: isCounter ? null : Number(activeDiningSession.id),
                payment_method: apiMethod,
                masked_details: paymentDetail,
                coupon_code: appliedCouponCode || ""
            };
            if (isDirect) {
                payload.direct_item = {
                    menu_item_id: directCheckoutItem.menu_item_id,
                    quantity: directCheckoutItem.quantity || 1
                };
            }

            $submitBtn.prop("disabled", true).text(apiMethod === "CASH" ? "Placing Order..." : "Opening Razorpay...");

            apiRequest("POST", "/api/v1/orders/", payload)
                .then(function (order) {
                    checkoutOrderCreatedForHold = true;
                    if (isDirect) {
                        directCheckoutItem = null;
                    } else {
                        currentCart = { items: [], item_count: 0, subtotal_amount: "0.00" };
                        updateCartBadge();
                    }
                    fetchCustomerOrders();
                    fetchMyTable();

                    if (Number(order.total_amount || 0) <= 0) {
                        $fb.removeClass("is-error").addClass("is-success").html(
                            "<strong>Order placed (" + esc(order.order_number) + ").</strong> " +
                            esc(order.table_label || "Counter Pickup") + " &middot; Total ₹0.00 (Fully discounted &amp; settled via " +
                            esc(order.coupon_code_snapshot || "coupon") + "). Track it inside Account &gt; Orders."
                        );
                        showOrderSuccessModal({
                            orderNumber: order.order_number,
                            statusLabel: "Settled Free",
                            subtitle: "Your order has been placed and settled via coupon.",
                            tableLabel: order.table_label || "Counter Pickup",
                            totalLabel: "₹0.00",
                            paymentLabel: "Fully Discounted (" + (order.coupon_code_snapshot || "Coupon") + ")"
                        });
                        return;
                    }

                    if (apiMethod === "CASH") {
                        $fb.removeClass("is-error").addClass("is-success").html(
                            "<strong>Order placed (" + esc(order.order_number) + ").</strong> " +
                            esc(order.table_label || "Counter Pickup") + " &middot; Total " + formatINR(order.total_amount) +
                            " via Cash at Counter (Pending counter confirmation). Track it inside Account &gt; Orders."
                        );
                        showOrderSuccessModal({
                            orderNumber: order.order_number,
                            statusLabel: "Order Confirmed",
                            subtitle: "Your order has been placed! Pay at the counter when ready.",
                            tableLabel: order.table_label || "Counter Pickup",
                            totalLabel: formatINR(order.total_amount),
                            paymentLabel: "Cash at Counter (Pending counter confirmation)"
                        });
                        return;
                    }

                    $fb.removeClass("is-error").addClass("is-success").text(
                        "Order " + order.order_number + " created. Opening Razorpay Test Mode checkout..."
                    );

                    return launchRazorpayCheckout(order.id, order.order_number, order.total_amount, $fb);
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                })
                .finally(function () {
                    $submitBtn.prop("disabled", false).text(apiMethod === "CASH" ? "Place Cash Order" : "Pay with Razorpay");
                });
        });

        // Account modal tabs & forms
        $(document).on("click", "[data-acc-tab]", function () {
            activeAccountTab = $(this).attr("data-acc-tab");
            renderAccountModal();
        });

        function setFieldErr(id, msg) {
            var $el = $("#" + id);
            if (msg) { $el.text(msg).addClass("is-visible"); }
            else { $el.text("").removeClass("is-visible"); }
        }

        $(document).on("submit", "#bbRegisterForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbAuthFeedback");
            var $btn = $("#bbRegSubmitBtn");
            var fullName = $.trim($("#regName").val());
            var email = $.trim($("#regEmail").val()).toLowerCase();
            var phone = $.trim($("#regPhone").val());
            var pw = $("#regPass").val() || "";
            setFieldErr("errRegName", "");
            setFieldErr("errRegEmail", "");
            setFieldErr("errRegPhone", "");
            setFieldErr("errRegPass", "");
            $fb.removeClass("is-success is-error").text("");
            var firstErr = "";
            if (!fullName) { setFieldErr("errRegName", "Enter your full name."); firstErr = firstErr || "Enter your full name."; }
            if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { setFieldErr("errRegEmail", "Enter a valid email address."); firstErr = firstErr || "Enter a valid email address."; }
            if (!phone || phone.replace(/\D/g, "").length < 10) { setFieldErr("errRegPhone", "Enter a valid 10-digit phone number."); firstErr = firstErr || "Enter a valid 10-digit phone number."; }
            if (pw.length < 8) { setFieldErr("errRegPass", "Password must be at least 8 characters."); firstErr = firstErr || "Password must be at least 8 characters."; }
            if (firstErr) {
                $fb.removeClass("is-success").addClass("is-error").text(firstErr);
                return;
            }
            var payload = {
                full_name: fullName,
                email: email,
                phone_no: phone,
                address: $.trim($("#regAddr").val()) || "Ahmedabad",
                password: pw
            };
            $btn.prop("disabled", true).html('<span class="bb_btn_spinner" aria-hidden="true"></span>Sending Verification Code...');
            apiRequest("POST", "/api/v1/auth/register/otp/request/", payload)
                .then(function (res) {
                    pendingRegDraft = { full_name: fullName, email: email, phone_no: phone, address: payload.address };
                    activeAccountTab = "register_otp";
                    renderAccountModal();
                    startOtpCountdown(res.expires_in_seconds || 300, res.cooldown_seconds || 60);
                    window.setTimeout(function () { $(".bb_otp_digit").first().focus(); }, 40);
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Register Account");
                    $fb.removeClass("is-success").addClass("is-error").text(err.message || "Could not send verification code.");
                });
        });

        $(document).on("input", ".bb_otp_digit", function () {
            var $this = $(this);
            var clean = ($this.val() || "").replace(/\D/g, "");
            if (clean.length > 1) {
                var chars = clean.slice(0, 6).split("");
                $(".bb_otp_digit").each(function (i) { $(this).val(chars[i] || ""); });
                $(".bb_otp_digit").eq(Math.min(chars.length - 1, 5)).focus();
                return;
            }
            $this.val(clean);
            if (clean) {
                var nextIdx = Number($this.attr("data-otp-idx")) + 1;
                if (nextIdx < 6) {
                    $(".bb_otp_digit[data-otp-idx='" + nextIdx + "']").focus();
                }
            }
        });

        $(document).on("keydown", ".bb_otp_digit", function (e) {
            var idx = Number($(this).attr("data-otp-idx"));
            if (e.key === "Backspace" && !$(this).val() && idx > 0) {
                $(".bb_otp_digit[data-otp-idx='" + (idx - 1) + "']").val("").focus();
            }
        });

        $(document).on("paste", ".bb_otp_digit", function (e) {
            var clip = (e.originalEvent && e.originalEvent.clipboardData && e.originalEvent.clipboardData.getData("text")) || "";
            var digits = clip.replace(/\D/g, "").slice(0, 6);
            if (digits.length) {
                e.preventDefault();
                $(".bb_otp_digit").each(function (i) { $(this).val(digits[i] || ""); });
                $(".bb_otp_digit").eq(Math.min(digits.length - 1, 5)).focus();
            }
        });

        $(document).on("click", "#bbOtpChangeEmailBtn", function () {
            stopOtpTimer();
            activeAccountTab = "register";
            renderAccountModal();
        });

        $(document).on("click", "#bbOtpResendBtn", function () {
            var $btn = $(this);
            var $fb = $("#bbAuthFeedback");
            $btn.prop("disabled", true).text("Sending...");
            apiRequest("POST", "/api/v1/auth/register/otp/resend/", {})
                .then(function (res) {
                    $fb.removeClass("is-error").addClass("is-success").text(res.detail || "New code sent.");
                    startOtpCountdown(res.expires_in_seconds || 300, res.cooldown_seconds || 60);
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                    updateOtpTimerLabels();
                });
        });

        $(document).on("submit", "#bbRegisterOtpForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbAuthFeedback");
            var $btn = $("#bbOtpVerifyBtn");
            var code = $(".bb_otp_digit").map(function () { return $(this).val(); }).get().join("");
            setFieldErr("errRegOtp", "");
            if (!/^\d{6}$/.test(code)) {
                setFieldErr("errRegOtp", "Enter all 6 digits.");
                $fb.removeClass("is-success").addClass("is-error").text("Enter all 6 digits.");
                return;
            }
            $btn.prop("disabled", true).html('<span class="bb_btn_spinner" aria-hidden="true"></span>Verifying...');
            apiRequest("POST", "/api/v1/auth/register/otp/verify/", { otp: code })
                .then(function (data) {
                    stopOtpTimer();
                    pendingRegDraft = null;
                    completeCustomerAuth(data, "Welcome, " + data.full_name + "!");
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Verify & Create Account");
                    setFieldErr("errRegOtp", err.message);
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("submit", "#bbLoginForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbAuthFeedback");
            var email = $.trim($("#loginEmail").val());
            var pw = $("#loginPass").val() || "";
            if (!email || !pw) {
                $fb.removeClass("is-success").addClass("is-error").text("Please enter both your email and password.");
                return;
            }
            if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
                $fb.removeClass("is-success").addClass("is-error").text("Please enter a valid email address.");
                return;
            }
            var payload = { email: email, password: pw };
            apiRequest("POST", "/api/v1/auth/login/", payload)
                .then(function (data) {
                    completeCustomerAuth(data, "Signed in as " + data.full_name + ".");
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("submit", "#bbForgotForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbAuthFeedback");
            var $btn = $("#bbForgotSubmitBtn");
            var email = $.trim($("#forgotEmail").val()).toLowerCase();
            setFieldErr("errForgotEmail", "");
            $fb.removeClass("is-success is-error").text("");
            if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
                setFieldErr("errForgotEmail", "Enter a valid registered email address.");
                $fb.removeClass("is-success").addClass("is-error").text("Enter a valid registered email address.");
                return;
            }
            $btn.prop("disabled", true).html('<span class="bb_btn_spinner" aria-hidden="true"></span>Sending Reset Code...');
            apiRequest("POST", "/api/v1/auth/password-reset/request/", { email: email })
                .then(function (res) {
                    pendingResetEmail = email;
                    activeAccountTab = "reset_confirm";
                    renderAccountModal();
                    startOtpCountdown(res.expires_in_seconds || 300, res.cooldown_seconds || 60);
                    window.setTimeout(function () { $(".bb_reset_otp_digit").first().focus(); }, 40);
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Send Reset Code");
                    $fb.removeClass("is-success").addClass("is-error").text(err.message || "Could not send reset code.");
                });
        });

        $(document).on("click", "#bbResetOtpResendBtn", function () {
            var $btn = $(this);
            var $fb = $("#bbAuthFeedback");
            $btn.prop("disabled", true).text("Sending...");
            apiRequest("POST", "/api/v1/auth/password-reset/resend/", {})
                .then(function (res) {
                    $fb.removeClass("is-error").addClass("is-success").text(res.detail || "New reset code sent.");
                    startOtpCountdown(res.expires_in_seconds || 300, res.cooldown_seconds || 60);
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                    updateOtpTimerLabels();
                });
        });

        $(document).on("submit", "#bbResetConfirmForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbAuthFeedback");
            var $btn = $("#bbResetConfirmBtn");
            var code = $(".bb_reset_otp_digit").map(function () { return $(this).val(); }).get().join("");
            var np = $("#resetNewPw").val() || "";
            var cp = $("#resetConfirmPw").val() || "";
            setFieldErr("errResetOtp", "");
            setFieldErr("errResetNewPw", "");
            setFieldErr("errResetConfirmPw", "");
            $fb.removeClass("is-success is-error").text("");
            var firstErr = "";
            if (!/^\d{6}$/.test(code)) { setFieldErr("errResetOtp", "Enter all 6 digits."); firstErr = firstErr || "Enter all 6 digits."; }
            if (np.length < 8) { setFieldErr("errResetNewPw", "New password must be at least 8 characters."); firstErr = firstErr || "New password must be at least 8 characters."; }
            if (np !== cp) { setFieldErr("errResetConfirmPw", "New passwords do not match."); firstErr = firstErr || "New passwords do not match."; }
            if (firstErr) {
                $fb.removeClass("is-success").addClass("is-error").text(firstErr);
                return;
            }
            $btn.prop("disabled", true).html('<span class="bb_btn_spinner" aria-hidden="true"></span>Resetting...');
            apiRequest("POST", "/api/v1/auth/password-reset/confirm/", {
                otp: code,
                new_password: np,
                confirm_password: cp
            })
                .then(function (res) {
                    stopOtpTimer();
                    pendingResetEmail = "";
                    activeAccountTab = "login";
                    renderAccountModal();
                    $("#bbAuthFeedback").removeClass("is-error").addClass("is-success").text(res.detail || "Password reset. Please log in.");
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Reset Password");
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("submit", "#bbProfileForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbProfileFeedback");
            var payload = {
                full_name: $.trim($("#profName").val()),
                phone_no: $.trim($("#profPhone").val()),
                address: $.trim($("#profAddr").val())
            };
            apiRequest("PATCH", "/api/v1/auth/me/", payload)
                .then(function (data) {
                    currentUser = data;
                    $fb.removeClass("is-error").addClass("is-success").text("Profile updated.");
                    showToast("Profile updated.");
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("submit", "#bbPasswordForm", function (e) {
            e.preventDefault();
            var $fb = $("#bbPasswordFeedback");
            var payload = {
                current_password: $("#pwCurrent").val(),
                new_password: $("#pwNew").val()
            };
            apiRequest("POST", "/api/v1/auth/password-change/", payload)
                .then(function () {
                    $("#pwCurrent, #pwNew").val("");
                    $fb.removeClass("is-error").addClass("is-success").text("Password updated successfully.");
                    showToast("Password updated.");
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("click", "#bbLogoutBtn", function () {
            apiRequest("POST", "/api/v1/auth/logout/")
                .then(function () {
                    currentUser = null;
                    pendingAuthAction = null;
                    activeAccountTab = "login";
                    updateAuthNavbarState();
                    closeOverlays();
                    fetchCart();
                    fetchCustomerNotifications();
                    fetchCustomerBookings();
                    fetchCustomerFeedbackData().then(function () {
                        renderSavedBookings();
                    });
                    showToast("Signed out.");
                })
                .catch(function (err) {
                    showToast(err.message);
                });
        });

        // Lightweight customer notification polling (pauses when tab is hidden, non-overlapping)
        var isPollingCustNotif = false;
        window.setInterval(function () {
            if (currentUser && !document.hidden && !isPollingCustNotif) {
                isPollingCustNotif = true;
                fetchCustomerNotifications().then(function () {
                    if ($("#bbNotificationsOverlay").hasClass("is-open")) {
                        renderNotificationsDrawer();
                    }
                }).finally(function () {
                    isPollingCustNotif = false;
                });
            }
        }, 20000);

        // Dedicated Admin Login & Logout
        $("#adminLoginForm").on("submit", function (e) {
            e.preventDefault();
            var $fb = $("#adminLoginFeedback");
            var nextUrl = $(this).attr("data-next-url") || "/portal/";
            var payload = {
                email: $.trim($("#adminEmail").val()),
                password: $("#adminPassword").val()
            };
            apiRequest("POST", "/api/v1/auth/admin/login/", payload)
                .then(function () {
                    $fb.removeClass("is-error").addClass("is-success").text("Signed in. Redirecting...");
                    window.location.href = nextUrl;
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("click", "#adminLogoutBtn", function () {
            apiRequest("POST", "/api/v1/auth/logout/")
                .then(function () {
                    window.location.href = "/portal/login/";
                })
                .catch(function (err) {
                    showToast(err.message);
                });
        });

        // Menu category filters + live search (delegated for dynamic API pills)
        $(document).on("click keydown", ".filters_menu li", function (e) {
            if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") { return; }
            if (e.type === "keydown") { e.preventDefault(); }
            var $btn = $(this);
            activeFilter = $btn.attr("data-filter") || "*";
            $(".filters_menu li").removeClass("active").attr("aria-pressed", "false");
            $btn.addClass("active").attr("aria-pressed", "true");
            applyMenuFilter();
        });

        var searchDebounceTimer = null;
        $("#menuSearchInput").on("input", function () {
            clearTimeout(searchDebounceTimer);
            searchDebounceTimer = setTimeout(applyMenuFilter, 150);
        });

        function checkBookingAvailability() {
            var $status = $("#bookingAvailabilityStatus");
            if (!$status.length) {
                return;
            }
            var dateVal = $("#bookDate").val();
            var timeVal = $("#bookTime").val();
            var guestsVal = Number($("#bookGuests").val() || 0);
            var pkgName = $("#bookPackage").val() || "Classic Cafe Table";
            var pkg = findPackageByName(pkgName);
            if (!dateVal || !timeVal || !guestsVal) {
                $status.text("");
                return;
            }
            var qs = "?date=" + encodeURIComponent(dateVal) +
                "&start_time=" + encodeURIComponent(timeVal) +
                "&guest_count=" + encodeURIComponent(guestsVal);
            if (pkg) {
                qs += "&package_id=" + encodeURIComponent(pkg.id);
            }
            apiRequest("GET", "/api/v1/bookings/availability/" + qs)
                .then(function (res) {
                    if (res.full_lounge) {
                        $status.css("color", res.is_available ? "#2c4c1e" : "#7d2a1c").text(res.detail || "");
                    } else if (res.is_available && res.available_tables && res.available_tables.length) {
                        var labels = res.available_tables.map(function (t) { return t.table_label + " (" + t.capacity + ")"; }).join(", ");
                        $status.css("color", "#2c4c1e").text("Available tables: " + labels);
                    } else {
                        $status.css("color", "#7d2a1c").text("No tables available for this slot (15-min buffer or full lounge conflict).");
                    }
                })
                .catch(function (err) {
                    $status.css("color", "#7d2a1c").text(err.message || "Unable to check availability.");
                });
        }

        $(document).on("change", "#bookPackage", function () {
            syncBookingOptionsForPackage();
            checkBookingAvailability();
        });
        $(document).on("change", "#bookDate, #bookTime, #bookGuests", checkBookingAvailability);

        // Event & Table Reservation form (MySQL backed via /api/v1/reservations/ and /api/v1/events/)
        $(".booking_form").on("submit", function (e) {
            e.preventDefault();
            var $form = $(this);
            var $fb = $form.find(".booking_feedback");
            $fb.removeClass("is-success is-error");

            if (!currentUser) {
                pendingAuthAction = { type: "booking" };
                $fb.addClass("is-error").text("Please sign in first to submit a table reservation or event booking.");
                activeAccountTab = "login";
                renderAccountModal();
                openOverlay("#bbAccountOverlay");
                return;
            }

            var eventType = $form.find('select[name="event_type"]').val() || "Table Reservation";
            var pkgName = $form.find('select[name="package"]').val() || "Classic Cafe Table";
            var bookingDate = $form.find('input[name="date"]').val();
            var startTime = $form.find('select[name="time"]').val();
            var guestCount = Number($form.find('select[name="guests"]').val() || 0);
            var specialReq = $.trim($form.find('textarea[name="special_request"], input[name="special_request"]').val() || "");

            if (!bookingDate || !startTime || !guestCount) {
                $fb.addClass("is-error").text("Select booking date, time, and number of guests to continue.");
                return;
            }

            var isPlainReservation = (eventType === "Table Reservation" && pkgName === "Classic Cafe Table");
            var promise;
            if (isPlainReservation) {
                promise = apiRequest("POST", "/api/v1/reservations/", {
                    reservation_date: bookingDate,
                    start_time: startTime,
                    duration_minutes: 60,
                    guest_count: guestCount,
                    special_request: specialReq
                });
            } else {
                var pkg = findPackageByName(pkgName);
                if (!pkg) {
                    $fb.addClass("is-error").text("Selected package is unavailable. Refresh the page and try again.");
                    return;
                }
                promise = apiRequest("POST", "/api/v1/events/", {
                    package_id: pkg.id,
                    event_type: eventType,
                    event_date: bookingDate,
                    start_time: startTime,
                    guest_count: guestCount,
                    special_request: specialReq
                });
            }

            promise
                .then(function (created) {
                    var code = created.reservation_code || created.booking_code;
                    var when = (created.reservation_date || created.event_date) + " at " + (created.start_time || "").slice(0, 5);
                    $fb.addClass("is-success").html(
                        "<strong>Booking submitted (" + esc(code) + ").</strong> " +
                        esc(created.table_label || "Full Lounge") + " on " + esc(when) +
                        " &middot; Status: " + esc(created.status || created.booking_status) + "."
                    );
                    $form[0].reset();
                    if (currentUser) {
                        $("#bookName").val(currentUser.full_name || "");
                        $("#bookPhone").val(currentUser.phone_no || "");
                        $("#bookEmail").val(currentUser.email || "");
                    }
                    if (typeof $.fn.niceSelect === "function") {
                        $form.find("select.nice-select").niceSelect("update");
                    }
                    $("#bookingAvailabilityStatus").text("");
                    return fetchCustomerBookings();
                })
                .then(function () {
                    renderSavedBookings();
                    showToast("Booking request saved.");
                })
                .catch(function (err) {
                    $fb.addClass("is-error").text(err.message);
                });
        });

        // Cancel reservation (2h notice)
        $(document).on("click", "[data-cancel-reservation]", function () {
            var id = $(this).attr("data-cancel-reservation");
            apiRequest("POST", "/api/v1/reservations/" + id + "/cancel/")
                .then(function (res) {
                    showToast("Reservation " + res.reservation_code + " cancelled.");
                    return fetchCustomerBookings();
                })
                .then(function () {
                    renderSavedBookings();
                    if ($("#bbAccountOverlay").hasClass("is-open")) {
                        renderAccountModal();
                    }
                    if ($("#bbActivityOverlay").hasClass("is-open")) {
                        renderActivityDrawer();
                    }
                })
                .catch(function (err) { showToast(err.message); });
        });

        // Cancel event booking (24h notice)
        $(document).on("click", "[data-cancel-event]", function () {
            var id = $(this).attr("data-cancel-event");
            apiRequest("POST", "/api/v1/events/" + id + "/cancel/")
                .then(function (ev) {
                    showToast("Event " + ev.booking_code + " cancelled.");
                    return fetchCustomerBookings();
                })
                .then(function () {
                    renderSavedBookings();
                    if ($("#bbAccountOverlay").hasClass("is-open")) {
                        renderAccountModal();
                    }
                    if ($("#bbActivityOverlay").hasClass("is-open")) {
                        renderActivityDrawer();
                    }
                })
                .catch(function (err) { showToast(err.message); });
        });

        // Dismissible cafe announcement bar
        $(document).on("click", ".cafe_notice_close", function () {
            $("#cafeNoticeBar").slideUp(180);
        });

        // Pre-select event package from package cards on book.html
        $(document).on("click", "[data-select-package]", function () {
            var pkg = $(this).attr("data-select-package");
            var $select = $("#bookPackage");
            if ($select.length) {
                $select.val(pkg).trigger("change");
                if (typeof $.fn.niceSelect === "function") {
                    $select.niceSelect("update");
                }
            }
            var target = document.getElementById("bookingFormCard");
            if (target) {
                target.scrollIntoView({ behavior: "smooth", block: "start" });
            }
            showToast(pkg + " selected in the booking form.");
        });

        // Star Rating Picker & Feedback Form (PDF Feedback Table)
        var selectedRating = 5;
        $(document).on("click", ".rating_star_btn", function () {
            selectedRating = Number($(this).attr("data-rating")) || 5;
            $(".rating_star_btn").each(function () {
                var val = Number($(this).attr("data-rating"));
                $(this).toggleClass("is-active", val <= selectedRating);
            });
        });

        $("#bbFeedbackForm").on("submit", function (e) {
            e.preventDefault();
            var $fb = $("#fbStatus");
            $fb.removeClass("is-success is-error");

            if (!currentUser) {
                pendingAuthAction = { type: "feedback" };
                $fb.addClass("is-error").text("Please sign in first to review a completed order.");
                activeAccountTab = "login";
                renderAccountModal();
                openOverlay("#bbAccountOverlay");
                return;
            }

            var orderId = Number($("#fbOrderSelect").val() || 0);
            var review = $.trim($("#fbReview").val());
            if (!orderId || !review) {
                $fb.addClass("is-error").text("Select a completed order and write a short review before submitting.");
                return;
            }

            var formEl = this;
            apiRequest("POST", "/api/v1/feedback/", {
                order_id: orderId,
                rating: selectedRating,
                review: review
            })
                .then(function () {
                    formEl.reset();
                    selectedRating = 5;
                    $(".rating_star_btn").addClass("is-active");
                    $fb.addClass("is-success").text("Thank you! Your review has been submitted and is pending admin approval.");
                    return Promise.all([fetchPublicFeedback(), fetchCustomerFeedbackData()]);
                })
                .then(function () {
                    renderFeedbackList();
                    showToast("Feedback submitted.");
                })
                .catch(function (err) {
                    $fb.addClass("is-error").text(err.message);
                });
        });

        $(document).on("click", "[data-read-notif]", function () {
            var id = $(this).attr("data-read-notif");
            apiRequest("POST", "/api/v1/notifications/" + id + "/read/")
                .then(function () { return fetchCustomerNotifications(); })
                .then(function () { renderNotificationsDrawer(); })
                .catch(function () {});
        });

        $(document).on("click", "#bbMarkAllReadBtn", function () {
            apiRequest("POST", "/api/v1/notifications/read-all/")
                .then(function () { return fetchCustomerNotifications(); })
                .then(function () {
                    renderNotificationsDrawer();
                    showToast("All notifications marked as read.");
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("input change", "#admFbSearch, #admFbRating, #admFbPublished", function () {
            loadAdminFeedbackPortal();
        });

        $(document).on("click", "[data-toggle-fb-id]", function () {
            var id = $(this).attr("data-toggle-fb-id");
            var nextPub = $(this).attr("data-toggle-fb-pub") === "true";
            apiRequest("PATCH", "/api/v1/admin/feedback/" + id + "/", { is_published: nextPub })
                .then(function (fb) {
                    loadAdminFeedbackPortal();
                    showToast("Feedback " + fb.feedback_code + (fb.is_published ? " published." : " hidden."));
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("input change", "#admCustSearch, #admCustStatus", function () {
            loadAdminCustomersPortal(1);
        });

        $(document).on("click", "#admCustPrevBtn", function () {
            if (admCustPage > 1) { loadAdminCustomersPortal(admCustPage - 1); }
        });

        $(document).on("click", "#admCustNextBtn", function () {
            loadAdminCustomersPortal(admCustPage + 1);
        });

        $(document).on("change", "#admRepPeriod", function () {
            var isCustom = $(this).val() === "custom";
            $("#admRepStart, #admRepEnd").prop("disabled", !isCustom);
            if (!isCustom) {
                loadAdminReportsPortal(1);
            }
        });

        $(document).on("click", "#admRepApplyBtn", function () {
            loadAdminReportsPortal(1);
        });

        $(document).on("click", "#admReportTabs .bb_report_tab", function () {
            admRepType = $(this).attr("data-report-type") || "overview";
            $("#admReportTabs .bb_report_tab").removeClass("is-active");
            $(this).addClass("is-active");
            syncReportSortOptions(admRepType);
            loadAdminReportsPortal(1);
        });

        $(document).on("input", "#admRepSearch", function () {
            if (admRepType !== "overview") {
                loadAdminReportsPortal(1);
            }
        });

        $(document).on("change", "#admRepSort", function () {
            if (admRepType !== "overview") {
                loadAdminReportsPortal(1);
            }
        });

        $(document).on("click", "#admRepPrevBtn", function () {
            if (admRepPage > 1) { loadAdminReportsPortal(admRepPage - 1); }
        });

        $(document).on("click", "#admRepNextBtn", function () {
            loadAdminReportsPortal(admRepPage + 1);
        });

        $(document).on("click", "#admPrintReportBtn", function () {
            window.print();
        });

        $(document).on("click", "#admExportCsvBtn", function () {
            window.location.href = "/api/v1/admin/reports/export/?" + buildReportQueryString(true);
        });

        $(document).on("change", "#mkScope", function () {
            var s = $(this).val();
            $("#mkCategoryWrap").toggle(s === "CATEGORY");
            $("#mkItemWrap").toggle(s === "ITEM");
        });

        $(document).on("submit", "#adminMarkupForm", function (e) {
            e.preventDefault();
            var $fb = $("#adminMarkupFeedback");
            var scope = $("#mkScope").val();
            var payload = {
                name: $.trim($("#mkName").val()),
                scope: scope,
                category: scope === "CATEGORY" ? Number($("#mkCategory").val()) : null,
                menu_item: scope === "ITEM" ? Number($("#mkItem").val()) : null,
                percentage: $("#mkPercent").val(),
                is_active: true
            };
            var formEl = this;
            apiRequest("POST", "/api/v1/admin/markups/", payload)
                .then(function (r) {
                    formEl.reset();
                    $("#mkScope").trigger("change");
                    $fb.removeClass("is-error").addClass("is-success").text("Added markup rule " + r.name + ".");
                    loadAdminMarkupsPortal();
                })
                .catch(function (err) { $fb.removeClass("is-success").addClass("is-error").text(err.message); });
        });

        $(document).on("click", "[data-toggle-mk-id]", function () {
            var id = $(this).attr("data-toggle-mk-id");
            var nextActive = $(this).attr("data-mk-active") === "true";
            apiRequest("PATCH", "/api/v1/admin/markups/" + id + "/", { is_active: nextActive })
                .then(function () { loadAdminMarkupsPortal(); showToast("Markup rule updated."); })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-delete-mk-id]", function () {
            var id = $(this).attr("data-delete-mk-id");
            apiRequest("DELETE", "/api/v1/admin/markups/" + id + "/")
                .then(function () { loadAdminMarkupsPortal(); showToast("Markup rule deleted."); })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("change", "#cpScope", function () {
            var s = $(this).val();
            $("#cpTargetWrap").toggle(s !== "ALL");
            $("#cpCategoriesWrap").toggle(s === "CATEGORY");
            $("#cpItemsWrap").toggle(s === "ITEM");
        });

        $(document).on("submit", "#adminCouponForm", function (e) {
            e.preventDefault();
            var $fb = $("#adminCouponFeedback");
            var scope = $("#cpScope").val();
            var payload = {
                code: $.trim($("#cpCode").val()).toUpperCase(),
                description: $.trim($("#cpDesc").val()),
                discount_type: $("#cpType").val(),
                discount_value: $("#cpValue").val(),
                min_order_amount: $("#cpMinOrder").val() || "0",
                max_discount_amount: $("#cpMaxDisc").val() || null,
                scope: scope,
                category_ids: scope === "CATEGORY" ? ($("#cpCategories").val() || []).map(Number) : [],
                item_ids: scope === "ITEM" ? ($("#cpItems").val() || []).map(Number) : [],
                valid_from: $("#cpValidFrom").val(),
                valid_until: $("#cpValidUntil").val(),
                total_usage_limit: $("#cpTotalLimit").val() ? Number($("#cpTotalLimit").val()) : null,
                per_customer_limit: Number($("#cpPerUserLimit").val() || 1),
                is_active: true
            };
            var formEl = this;
            apiRequest("POST", "/api/v1/admin/coupons/", payload)
                .then(function (cp) {
                    formEl.reset();
                    $("#cpScope").trigger("change");
                    $fb.removeClass("is-error").addClass("is-success").text("Created coupon " + cp.code + ".");
                    loadAdminCouponsPortal();
                })
                .catch(function (err) { $fb.removeClass("is-success").addClass("is-error").text(err.message); });
        });

        $(document).on("click", "[data-toggle-cp-id]", function () {
            var id = $(this).attr("data-toggle-cp-id");
            var nextActive = $(this).attr("data-cp-active") === "true";
            apiRequest("PATCH", "/api/v1/admin/coupons/" + id + "/", { is_active: nextActive })
                .then(function () { loadAdminCouponsPortal(); showToast("Coupon updated."); })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-delete-cp-id]", function () {
            var id = $(this).attr("data-delete-cp-id");
            apiRequest("DELETE", "/api/v1/admin/coupons/" + id + "/")
                .then(function () { loadAdminCouponsPortal(); showToast("Coupon deleted."); })
                .catch(function (err) { showToast(err.message); });
        });

        // Responsive Admin Sidebar Drawer
        function closeAdminSidebar() {
            $("#adminSidebar, #adminSidebarBackdrop").removeClass("is-open");
            $("#adminSidebarToggle").attr("aria-expanded", "false");
        }

        $(document).on("click", "#adminSidebarToggle", function () {
            var isOpen = $("#adminSidebar").toggleClass("is-open").hasClass("is-open");
            $("#adminSidebarBackdrop").toggleClass("is-open", isOpen);
            $(this).attr("aria-expanded", isOpen ? "true" : "false");
        });

        $(document).on("click", "#adminSidebarBackdrop", closeAdminSidebar);

        $(document).on("keydown", function (e) {
            if (e.key === "Escape" && $("#adminSidebar").hasClass("is-open")) {
                closeAdminSidebar();
            }
        });

        // Admin Portal Tabs & Demo Actions
        $(document).on("click", "[data-admin-tab]", function () {
            var tab = $(this).attr("data-admin-tab");
            $("[data-admin-tab]").removeClass("active");
            $(this).addClass("active");
            $(".admin_panel").removeClass("is-active");
            $("#" + tab).addClass("is-active");
        });

        $(document).on("click", "[data-toggle-menu-id]", function () {
            var id = $(this).attr("data-toggle-menu-id");
            var currentlyAvail = $(this).attr("data-menu-avail") === "true";
            apiRequest("PATCH", "/api/v1/admin/menu/items/" + id + "/", { is_available: !currentlyAvail })
                .then(function (item) {
                    loadAdminMenuPortal();
                    showToast(item.name + " marked " + (item.is_available ? "Available" : "Sold Out") + ".");
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-save-price-id]", function () {
            var id = $(this).attr("data-save-price-id");
            var price = $('[data-price-input="' + id + '"]').val();
            apiRequest("PATCH", "/api/v1/admin/menu/items/" + id + "/", { price: price })
                .then(function (item) {
                    loadAdminMenuPortal();
                    showToast("Updated " + item.name + " price to " + formatINR(item.price) + ".");
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-delete-menu-id]", function () {
            var id = $(this).attr("data-delete-menu-id");
            apiRequest("DELETE", "/api/v1/admin/menu/items/" + id + "/")
                .then(function () {
                    loadAdminMenuPortal();
                    showToast("Menu item deleted.");
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-toggle-cat-id]", function () {
            var id = $(this).attr("data-toggle-cat-id");
            var currentlyActive = $(this).attr("data-cat-active") === "true";
            apiRequest("PATCH", "/api/v1/admin/menu/categories/" + id + "/", { is_active: !currentlyActive })
                .then(function (cat) {
                    loadAdminMenuPortal();
                    showToast(cat.name + " marked " + (cat.is_active ? "Active" : "Inactive") + ".");
                })
                .catch(function (err) { showToast(err.message); });
        });

        function uploadMenuItemImageFile(itemId, file) {
            if (!file) { return Promise.resolve(null); }
            if (file.size > 5 * 1024 * 1024) {
                return Promise.reject(new Error("Image size must be 5 MB or less."));
            }
            var fd = new FormData();
            fd.append("image", file);
            return fetch("/api/v1/admin/menu/items/" + itemId + "/image/", {
                method: "POST",
                credentials: "same-origin",
                headers: { "X-CSRFToken": getCookie("csrftoken") },
                body: fd
            }).then(function (res) {
                return res.json().catch(function () { return {}; }).then(function (data) {
                    if (!res.ok) {
                        throw new Error((data && (data.detail || (data.error && data.error.message))) || "Image upload failed.");
                    }
                    return data;
                });
            });
        }

        $(document).on("click", "[data-upload-img-btn]", function () {
            var id = $(this).attr("data-upload-img-btn");
            $('[data-upload-img-input="' + id + '"]').trigger("click");
        });

        $(document).on("change", "[data-upload-img-input]", function () {
            var id = $(this).attr("data-upload-img-input");
            var file = this.files && this.files[0];
            if (!file) { return; }
            var $fb = $("#adminMenuFeedback");
            $fb.removeClass("is-error").addClass("is-success").text("Uploading image to Cloudinary...");
            uploadMenuItemImageFile(id, file)
                .then(function (item) {
                    $fb.removeClass("is-error").addClass("is-success").text("Uploaded Cloudinary image for " + item.name + ".");
                    loadAdminMenuPortal();
                    showToast("Image updated for " + item.name + ".");
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                    showToast(err.message);
                });
        });

        $(document).on("click", "[data-remove-img-id]", function () {
            var id = $(this).attr("data-remove-img-id");
            apiRequest("DELETE", "/api/v1/admin/menu/items/" + id + "/image/")
                .then(function (item) {
                    loadAdminMenuPortal();
                    showToast("Removed Cloudinary image for " + item.name + " (using local fallback).");
                })
                .catch(function (err) { showToast(err.message); });
        });

        $("#adminAddMenuForm").on("submit", function (e) {
            e.preventDefault();
            var $fb = $("#adminMenuFeedback");
            var fileInput = document.getElementById("admItemFile");
            var selectedFile = fileInput && fileInput.files && fileInput.files[0];
            var payload = {
                item_code: $.trim($("#admItemCode").val()),
                name: $.trim($("#admItemName").val()),
                category: Number($("#admItemCat").val()),
                price: $("#admItemPrice").val(),
                image_path: $("#admItemImage").val(),
                description: $.trim($("#admItemDesc").val()),
                is_available: true
            };
            var formEl = this;
            apiRequest("POST", "/api/v1/admin/menu/items/", payload)
                .then(function (item) {
                    if (selectedFile) {
                        return uploadMenuItemImageFile(item.id, selectedFile)
                            .then(function (updated) { return updated || item; })
                            .catch(function (upErr) {
                                $fb.removeClass("is-success").addClass("is-error").text("Item added, but image upload failed: " + upErr.message);
                                return item;
                            });
                    }
                    return item;
                })
                .then(function (item) {
                    formEl.reset();
                    if (!$fb.hasClass("is-error")) {
                        $fb.removeClass("is-error").addClass("is-success").text("Added " + item.name + " (" + formatINR(item.price) + ").");
                    }
                    loadAdminMenuPortal();
                    showToast("Added " + item.name + " to MySQL menu.");
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $("#adminAddCategoryForm").on("submit", function (e) {
            e.preventDefault();
            var $fb = $("#adminMenuFeedback");
            var payload = {
                name: $.trim($("#admCatName").val()),
                slug: $.trim($("#admCatSlug").val()),
                display_order: Number($("#admCatOrder").val() || 0),
                is_active: true
            };
            var formEl = this;
            apiRequest("POST", "/api/v1/admin/menu/categories/", payload)
                .then(function (cat) {
                    formEl.reset();
                    $fb.removeClass("is-error").addClass("is-success").text("Added category " + cat.name + ".");
                    loadAdminMenuPortal();
                })
                .catch(function (err) {
                    $fb.removeClass("is-success").addClass("is-error").text(err.message);
                });
        });

        $(document).on("click", "[data-order-action]", function () {
            var $btn = $(this);
            var id = $btn.attr("data-order-action");
            var nextStatus = $btn.attr("data-next-status");
            if (nextStatus === "CANCELLED" && !window.confirm("Are you sure you want to cancel this order?")) {
                return;
            }
            $btn.closest(".admin_fast_actions").find("button").prop("disabled", true);
            apiRequest("PATCH", "/api/v1/admin/orders/" + id + "/", { order_status: nextStatus })
                .then(function (ord) {
                    loadAdminOrdersPortal();
                    showToast("Order " + ord.order_number + " set to " + ord.order_status + ".");
                })
                .catch(function (err) {
                    loadAdminOrdersPortal();
                    showToast(err.message);
                });
        });

        $(document).on("change", "#adminWaitThreshold", function () {
            loadAdminOrdersPortal();
        });

        // Admin Notification Bell, Sound Toggle & Lightweight Visibility-Aware Polling
        var prevAdminUnread = null;
        var adminSoundEnabled = (function () {
            try { return window.localStorage.getItem("bb_admin_sound_enabled") === "1"; } catch (e) { return false; }
        })();

        function syncAdminSoundIcon() {
            var $btn = $("#adminSoundToggle");
            if (!$btn.length) { return; }
            $btn.toggleClass("is-active", adminSoundEnabled);
            $btn.find("i").toggleClass("fa-volume-up", adminSoundEnabled).toggleClass("fa-volume-off", !adminSoundEnabled);
        }

        function playAdminNotificationChime() {
            if (!adminSoundEnabled) { return; }
            playNotificationChime();
        }

        function loadAdminNotifications() {
            if (!$("#adminNotifBellBtn").length) { return; }
            apiRequest("GET", "/api/v1/admin/notifications/")
                .then(function (data) {
                    var unread = Number((data && data.unread_count) || 0);
                    var items = (data && data.results) || [];
                    $("#adminNotifBadge").text(unread).attr("data-count", unread);
                    if (prevAdminUnread !== null && unread > prevAdminUnread) {
                        playAdminNotificationChime();
                    }
                    prevAdminUnread = unread;

                    var $list = $("#adminNotifList");
                    if (!$list.length) { return; }
                    $list.html(
                        items.length ? items.map(function (n) {
                            var dateTxt = n.created_at ? n.created_at.slice(0, 16).replace("T", " ") : "";
                            var dest = "/portal/orders/";
                            if (n.notification_type === "PAYMENT") { dest = "/portal/payments/"; }
                            else if (n.notification_type === "RESERVATION") { dest = "/portal/reservations/"; }
                            else if (n.notification_type === "EVENT_BOOKING") { dest = "/portal/events/"; }
                            return '' +
                                '<div class="bb_notif_item ' + (n.is_read ? '' : 'is-unread') + '" data-admin-read-notif="' + esc(n.id) + '">' +
                                '  <div class="d-flex justify-content-between align-items-center mb-1">' +
                                '    <strong>' + (n.is_read ? '' : '<span class="bb_notif_dot" aria-hidden="true"></span>') + esc(n.title) + '</strong>' +
                                '    <small class="text-muted">' + esc(dateTxt) + '</small>' +
                                '  </div>' +
                                '  <p class="mb-1" style="font-size:12.5px;">' + esc(n.message) + '</p>' +
                                '  <a href="' + dest + '" class="admin_action_btn" style="text-decoration:none;">Open</a>' +
                                '</div>';
                        }).join("") : '<p class="text-muted text-center py-3 mb-0" style="font-size:13px;">No admin alerts yet.</p>'
                    );
                })
                .catch(function () {});
        }

        // Admin Staff Accounts Management (/portal/staff/)
        function loadAdminStaffAccounts() {
            var $tb = $("#adminStaffTbody");
            if (!$tb.length) { return; }
            apiRequest("GET", "/api/v1/admin/staff/")
                .then(function (rows) {
                    $tb.html(
                        rows.length ? rows.map(function (s) {
                            var badge = s.is_active
                                ? '<span class="status_badge is-completed">Active</span>'
                                : '<span class="status_badge is-cancelled">Inactive</span>';
                            var toggleLabel = s.is_active ? "Deactivate" : "Activate";
                            return '' +
                                '<tr>' +
                                '  <td><code>' + esc(s.staff_code) + '</code></td>' +
                                '  <td>' + esc(s.full_name) + '</td>' +
                                '  <td>' + esc(s.email) + '</td>' +
                                '  <td>' + esc(s.role) + '</td>' +
                                '  <td>' + badge + '</td>' +
                                '  <td><button type="button" class="admin_action_btn" data-toggle-staff="' + s.id + '" data-next-active="' + (!s.is_active) + '">' + toggleLabel + '</button></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="6" class="text-center text-muted py-4">No floor staff accounts yet.</td></tr>'
                    );
                })
                .catch(function (err) {
                    $tb.html('<tr><td colspan="6" class="text-danger text-center py-3">' + esc(err.message) + '</td></tr>');
                });
        }

        if ($("#adminStaffTbody").length) {
            loadAdminStaffAccounts();
        }
        $("#adminStaffRefreshBtn").on("click", loadAdminStaffAccounts);

        $("#adminStaffCreateForm").on("submit", function (e) {
            e.preventDefault();
            var $fb = $("#adminStaffFeedback");
            var $btn = $("#adminStaffSubmitBtn");
            $fb.removeClass("is-error is-success").text("");
            var payload = {
                full_name: $.trim($("#stfFullName").val()),
                email: $.trim($("#stfEmail").val()).toLowerCase(),
                phone_no: $.trim($("#stfPhone").val()),
                role: $("#stfRole").val(),
                password: $("#stfPassword").val()
            };
            $btn.prop("disabled", true).text("Creating...");
            apiRequest("POST", "/api/v1/admin/staff/", payload)
                .then(function (created) {
                    $btn.prop("disabled", false).text("Create Staff Account");
                    $("#stfFullName, #stfEmail, #stfPhone, #stfPassword").val("");
                    $fb.addClass("is-success").text("Created staff " + created.staff_code + " (" + created.email + ").");
                    loadAdminStaffAccounts();
                    showToast("Staff account created.");
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Create Staff Account");
                    $fb.addClass("is-error").text(err.message || "Could not create staff account.");
                });
        });

        $(document).on("click", "[data-toggle-staff]", function () {
            var sid = $(this).attr("data-toggle-staff");
            var nextActive = $(this).attr("data-next-active") === "true";
            apiRequest("PATCH", "/api/v1/admin/staff/" + sid + "/", { is_active: nextActive })
                .then(function () {
                    loadAdminStaffAccounts();
                    showToast("Staff status updated.");
                })
                .catch(function (err) { showToast(err.message); });
        });

        syncAdminSoundIcon();
        if ($("#adminNotifBellBtn").length) {
            loadAdminNotifications();
        }

        $(document).on("click", "#adminNotifBellBtn", function (e) {
            e.stopPropagation();
            var $pop = $("#adminNotifPopover");
            var isHidden = $pop.prop("hidden");
            $pop.prop("hidden", !isHidden);
            if (isHidden) {
                loadAdminNotifications();
                if (Number($("#adminNotifBadge").attr("data-count") || 0) > 0) {
                    prevAdminUnread = 0;
                    $("#adminNotifBadge").text(0).attr("data-count", 0);
                    apiRequest("POST", "/api/v1/admin/notifications/read-all/")
                        .then(function () { loadAdminNotifications(); })
                        .catch(function () {});
                }
            }
        });

        $(document).on("click", "#adminSoundToggle", function () {
            adminSoundEnabled = !adminSoundEnabled;
            try { window.localStorage.setItem("bb_admin_sound_enabled", adminSoundEnabled ? "1" : "0"); } catch (e) {}
            // Admin Staff Accounts Management (/portal/staff/)
        function loadAdminStaffAccounts() {
            var $tb = $("#adminStaffTbody");
            if (!$tb.length) { return; }
            apiRequest("GET", "/api/v1/admin/staff/")
                .then(function (rows) {
                    $tb.html(
                        rows.length ? rows.map(function (s) {
                            var badge = s.is_active
                                ? '<span class="status_badge is-completed">Active</span>'
                                : '<span class="status_badge is-cancelled">Inactive</span>';
                            var toggleLabel = s.is_active ? "Deactivate" : "Activate";
                            return '' +
                                '<tr>' +
                                '  <td><code>' + esc(s.staff_code) + '</code></td>' +
                                '  <td>' + esc(s.full_name) + '</td>' +
                                '  <td>' + esc(s.email) + '</td>' +
                                '  <td>' + esc(s.role) + '</td>' +
                                '  <td>' + badge + '</td>' +
                                '  <td><button type="button" class="admin_action_btn" data-toggle-staff="' + s.id + '" data-next-active="' + (!s.is_active) + '">' + toggleLabel + '</button></td>' +
                                '</tr>';
                        }).join("") : '<tr><td colspan="6" class="text-center text-muted py-4">No floor staff accounts yet.</td></tr>'
                    );
                })
                .catch(function (err) {
                    $tb.html('<tr><td colspan="6" class="text-danger text-center py-3">' + esc(err.message) + '</td></tr>');
                });
        }

        if ($("#adminStaffTbody").length) {
            loadAdminStaffAccounts();
        }
        $("#adminStaffRefreshBtn").on("click", loadAdminStaffAccounts);

        $("#adminStaffCreateForm").on("submit", function (e) {
            e.preventDefault();
            var $fb = $("#adminStaffFeedback");
            var $btn = $("#adminStaffSubmitBtn");
            $fb.removeClass("is-error is-success").text("");
            var payload = {
                full_name: $.trim($("#stfFullName").val()),
                email: $.trim($("#stfEmail").val()).toLowerCase(),
                phone_no: $.trim($("#stfPhone").val()),
                role: $("#stfRole").val(),
                password: $("#stfPassword").val()
            };
            $btn.prop("disabled", true).text("Creating...");
            apiRequest("POST", "/api/v1/admin/staff/", payload)
                .then(function (created) {
                    $btn.prop("disabled", false).text("Create Staff Account");
                    $("#stfFullName, #stfEmail, #stfPhone, #stfPassword").val("");
                    $fb.addClass("is-success").text("Created staff " + created.staff_code + " (" + created.email + ").");
                    loadAdminStaffAccounts();
                    showToast("Staff account created.");
                })
                .catch(function (err) {
                    $btn.prop("disabled", false).text("Create Staff Account");
                    $fb.addClass("is-error").text(err.message || "Could not create staff account.");
                });
        });

        $(document).on("click", "[data-toggle-staff]", function () {
            var sid = $(this).attr("data-toggle-staff");
            var nextActive = $(this).attr("data-next-active") === "true";
            apiRequest("PATCH", "/api/v1/admin/staff/" + sid + "/", { is_active: nextActive })
                .then(function () {
                    loadAdminStaffAccounts();
                    showToast("Staff status updated.");
                })
                .catch(function (err) { showToast(err.message); });
        });

        syncAdminSoundIcon();
            if (adminSoundEnabled) {
                playAdminNotificationChime();
                showToast("Admin notification sound enabled.");
            } else {
                showToast("Admin notification sound muted.");
            }
        });

        $(document).on("click", "[data-admin-read-notif]", function () {
            var id = $(this).attr("data-admin-read-notif");
            apiRequest("POST", "/api/v1/admin/notifications/" + id + "/read/")
                .then(function () { loadAdminNotifications(); })
                .catch(function () {});
        });

        $(document).on("click", "#adminMarkAllReadBtn", function () {
            apiRequest("POST", "/api/v1/admin/notifications/read-all/")
                .then(function () {
                    loadAdminNotifications();
                    showToast("All admin alerts marked as read.");
                })
                .catch(function () {});
        });

        // Lightweight visibility-aware admin polling (pauses when tab is hidden, non-overlapping)
        var isPollingAdmin = false;
        window.setInterval(function () {
            if (document.hidden || isPollingAdmin) { return; }
            var tasks = [];
            if ($("#adminNotifBellBtn").length) {
                tasks.push(loadAdminNotifications());
            }
            if ($("#adminOrdersTbody").length) {
                tasks.push(loadAdminOrdersPortal());
            }
            if (tasks.length) {
                isPollingAdmin = true;
                Promise.all(tasks).finally(function () { isPollingAdmin = false; });
            }
        }, 25000);

        $(document).on("click", "[data-confirm-payment-id]", function () {
            var $btn = $(this);
            if ($btn.prop("disabled")) { return; }
            var id = $btn.attr("data-confirm-payment-id");
            $btn.prop("disabled", true);
            apiRequest("PATCH", "/api/v1/admin/payments/" + id + "/", { payment_status: "PAID" })
                .then(function (p) {
                    loadAdminPaymentsPortal();
                    showToast("Payment for " + p.order_number + " confirmed Paid.");
                })
                .catch(function (err) {
                    $btn.prop("disabled", false);
                    showToast(err.message);
                });
        });

        $(document).on("click", "[data-admin-res-id]", function () {
            var id = $(this).attr("data-admin-res-id");
            var nextStatus = $(this).attr("data-admin-res-status");
            apiRequest("PATCH", "/api/v1/admin/reservations/" + id + "/", { status: nextStatus })
                .then(function (r) {
                    loadAdminBookingsPortal();
                    showToast("Reservation " + r.reservation_code + " set to " + r.status + ".");
                })
                .catch(function (err) { showToast(err.message); });
        });

        $(document).on("click", "[data-admin-evt-id]", function () {
            var id = $(this).attr("data-admin-evt-id");
            var nextStatus = $(this).attr("data-admin-evt-status");
            apiRequest("PATCH", "/api/v1/admin/events/" + id + "/", { status: nextStatus })
                .then(function (ev) {
                    loadAdminBookingsPortal();
                    showToast("Event " + ev.booking_code + " set to " + ev.booking_status + ".");
                })
                .catch(function (err) { showToast(err.message); });
        });

        // Owl Carousel Testimonials
        if (typeof $.fn.owlCarousel === "function" && $(".client_owl-carousel").length) {
            $(".client_owl-carousel").owlCarousel({
                loop: true,
                margin: 0,
                dots: false,
                nav: true,
                autoplay: true,
                autoplayHoverPause: true,
                navText: [
                    '<i class="fa fa-angle-left" aria-hidden="true"></i>',
                    '<i class="fa fa-angle-right" aria-hidden="true"></i>'
                ],
                responsive: {
                    0: { items: 1 },
                    768: { items: 2 },
                    1000: { items: 2 }
                }
            });
            $(".client_owl-carousel .owl-prev").attr("aria-label", "Previous review");
            $(".client_owl-carousel .owl-next").attr("aria-label", "Next review");
        }
        // Phase 13B: Scroll reveal & subtle GPU hero parallax (pauses when off-screen, respects reduced motion)
        initMotionAndPerf();
    });

    function prefersReducedMotion() {
        return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    }

    function animateStatCounter($el, targetVal, prefix) {
        if (!$el.length) {
            return;
        }
        var num = Number(targetVal || 0);
        var formatted = (prefix || "") + (prefix === "₹" ? Math.round(num).toLocaleString("en-IN") : String(Math.round(num)));
        if (prefersReducedMotion() || !window.requestAnimationFrame || num <= 0) {
            $el.text(formatted);
            return;
        }
        var duration = 420;
        var startTs = null;
        function tick(ts) {
            if (!startTs) { startTs = ts; }
            var progress = Math.min(1, (ts - startTs) / duration);
            var eased = 1 - Math.pow(1 - progress, 3);
            var cur = Math.round(num * eased);
            $el.text((prefix || "") + (prefix === "₹" ? cur.toLocaleString("en-IN") : String(cur)));
            if (progress < 1) {
                window.requestAnimationFrame(tick);
            } else {
                $el.text(formatted);
            }
        }
        window.requestAnimationFrame(tick);
    }

    function initMotionAndPerf() {
        var revealTargets = document.querySelectorAll(
            ".heading_container, .offer_section .box, .about_section .detail-box, .bb_record_card"
        );
        if (revealTargets.length) {
            if (prefersReducedMotion() || !("IntersectionObserver" in window)) {
                revealTargets.forEach(function (el) { el.classList.add("is-visible"); });
            } else {
                var io = new IntersectionObserver(function (entries, observer) {
                    entries.forEach(function (entry) {
                        if (entry.isIntersecting) {
                            entry.target.classList.add("is-visible");
                            observer.unobserve(entry.target);
                        }
                    });
                }, { threshold: 0.12, rootMargin: "0px 0px -24px 0px" });
                revealTargets.forEach(function (el) {
                    el.classList.add("bb_reveal");
                    io.observe(el);
                });
            }
        }

        // Subtle GPU hero parallax (desktop >= 768px only, paused when hero leaves viewport)
        var heroImg = document.querySelector(".hero_area .bg-box img");
        var heroArea = document.querySelector(".hero_area");
        if (heroImg && heroArea && !prefersReducedMotion() && window.innerWidth >= 768 && "IntersectionObserver" in window) {
            var heroVisible = true;
            var rafPending = false;
            var heroIo = new IntersectionObserver(function (entries) {
                heroVisible = entries[0] ? entries[0].isIntersecting : false;
            }, { threshold: 0 });
            heroIo.observe(heroArea);

            window.addEventListener("scroll", function () {
                if (!heroVisible || rafPending) {
                    return;
                }
                rafPending = true;
                window.requestAnimationFrame(function () {
                    var y = Math.min(48, Math.max(0, window.scrollY * 0.14));
                    heroImg.style.transform = "translate3d(0, " + y.toFixed(1) + "px, 0)";
                    rafPending = false;
                });
            }, { passive: true });
        }
    }

    // Expose Google Map callback centered on Khokhra, Maninagar, Ahmedabad (from PDF)
    window.myMap = function () {
        var mapElement = document.getElementById("googleMap");
        if (!mapElement || typeof google === "undefined" || !google.maps) {
            return;
        }
        var mapProp = {
            center: new google.maps.LatLng(22.9969, 72.6075),
            zoom: 15
        };
        new google.maps.Map(mapElement, mapProp);
    };
})();
