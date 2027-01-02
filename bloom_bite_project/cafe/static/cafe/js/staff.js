(function () {
    "use strict";

    function getCookie(name) {
        var val = "";
        document.cookie.split(";").forEach(function (part) {
            var p = part.trim();
            if (p.indexOf(name + "=") === 0) {
                val = decodeURIComponent(p.slice(name.length + 1));
            }
        });
        return val;
    }

    function ensureCsrf() {
        var token = getCookie("csrftoken");
        if (token) { return Promise.resolve(token); }
        return fetch("/api/v1/auth/csrf/", { credentials: "same-origin" })
            .then(function () { return getCookie("csrftoken"); });
    }

    function api(method, url, body) {
        var isSafe = method === "GET" || method === "HEAD";
        var prep = isSafe ? Promise.resolve("") : ensureCsrf();
        return prep.then(function (csrf) {
            var headers = { "Accept": "application/json" };
            var opts = { method: method, credentials: "same-origin", headers: headers };
            if (!isSafe) {
                headers["Content-Type"] = "application/json";
                headers["X-CSRFToken"] = csrf || getCookie("csrftoken");
                opts.body = JSON.stringify(body || {});
            }
            return fetch(url, opts).then(function (res) {
                return res.json().catch(function () { return {}; }).then(function (data) {
                    if (!res.ok) {
                        var msg = (data && (data.detail || data.message)) || "Request failed";
                        if (!data.detail && data && typeof data === "object") {
                            var firstKey = Object.keys(data)[0];
                            if (firstKey && Array.isArray(data[firstKey])) {
                                msg = data[firstKey][0];
                            }
                        }
                        throw new Error(msg);
                    }
                    return data;
                });
            });
        });
    }

    function esc(s) {
        return String(s == null ? "" : s)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    var toastTimer = null;
    function showStaffToast(msg) {
        var $t = $(".demo_toast");
        if (!$t.length) {
            $t = $('<div class="demo_toast" role="status" aria-live="polite"><span class="bb_toast_msg"></span></div>').appendTo("body");
        }
        $t.removeClass("is-visible");
        void $t[0].offsetWidth;
        $t.find(".bb_toast_msg").text(msg);
        $t.addClass("is-visible");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { $t.removeClass("is-visible"); }, 3000);
    }

    // Standards-compliant ISO/IEC 18004 QR Code renderer on Canvas (with 4-module quiet zone)
    function drawTableQrCanvas(canvas, text) {
        if (!canvas || !canvas.getContext) { return; }
        var ctx = canvas.getContext("2d");
        var size = canvas.width;
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, size, size);
        if (!window.BloomQR || typeof window.BloomQR.encodeMatrix !== "function") { return; }
        var qr = window.BloomQR.encodeMatrix(text);
        var quiet = 4;
        var totalModules = qr.size + quiet * 2;
        var cell = Math.max(1, Math.floor(size / totalModules));
        var ox = Math.floor((size - cell * totalModules) / 2);
        var oy = ox;
        ctx.fillStyle = "#111111";
        for (var r = 0; r < qr.size; r++) {
            for (var c = 0; c < qr.size; c++) {
                if (qr.modules[r][c]) {
                    ctx.fillRect(ox + (c + quiet) * cell, oy + (r + quiet) * cell, cell, cell);
                }
            }
        }
    }

    // Staff Login Page
    $("#staffLoginForm").on("submit", function (e) {
        e.preventDefault();
        var $fb = $("#staffLoginFeedback");
        var $btn = $("#staffLoginSubmitBtn");
        var nextUrl = $(this).attr("data-next-url") || "/staff/";
        var email = $.trim($("#staffLoginEmail").val()).toLowerCase();
        var password = $("#staffLoginPassword").val() || "";
        $fb.removeClass("is-error is-success").text("");
        if (!email || !password) {
            $fb.addClass("is-error").text("Enter your staff email and password.");
            return;
        }
        $btn.prop("disabled", true).text("Signing in...");
        api("POST", "/api/v1/auth/staff/login/", { email: email, password: password })
            .then(function () {
                $fb.addClass("is-success").text("Signed in. Opening floor dashboard...");
                window.location.href = nextUrl;
            })
            .catch(function (err) {
                $btn.prop("disabled", false).text("Sign In to Staff Floor");
                $fb.addClass("is-error").text(err.message || "Login failed.");
            });
    });

    if (!$("#staffFloorGrid").length) {
        return;
    }

    // Staff Floor Dashboard Logic
    var lastFloorSig = "";
    var lastOrdersSig = "";
    var prevUnread = null;
    var soundEnabled = false;
    try { soundEnabled = window.localStorage.getItem("bb_staff_sound") === "1"; } catch (e) {}

    function syncSoundBtn() {
        $("#staffSoundToggle").toggleClass("is-active", soundEnabled);
        $("#staffSoundToggle i")
            .toggleClass("fa-volume-up", soundEnabled)
            .toggleClass("fa-volume-off", !soundEnabled);
    }
    syncSoundBtn();

    function playChime(kind) {
        if (!soundEnabled) { return; }
        try {
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) { return; }
            var ctx = new AudioCtx();
            if (ctx.state === "suspended") { ctx.resume().catch(function () {}); }
            var now = ctx.currentTime;
            var osc = ctx.createOscillator();
            var gain = ctx.createGain();
            osc.type = kind === "request" ? "triangle" : "sine";
            if (kind === "request") {
                osc.frequency.setValueAtTime(660, now);
                osc.frequency.setValueAtTime(880, now + 0.11);
            } else {
                osc.frequency.setValueAtTime(880, now);
                osc.frequency.setValueAtTime(1046.5, now + 0.09);
            }
            gain.gain.setValueAtTime(0.06, now);
            gain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);
            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start(now);
            osc.stop(now + 0.29);
        } catch (e) {}
    }

    var failedPolls = 0;
    function setConnectionState(state) {
        var $pill = $("#staffConnPill");
        var $txt = $("#staffConnText");
        if (!$pill.length) { return; }
        $pill.removeClass("is-reconnecting is-disconnected");
        if (state === "live") {
            failedPolls = 0;
            $txt.text("Live");
        } else if (state === "reconnecting") {
            $pill.addClass("is-reconnecting");
            $txt.text("Reconnecting...");
        } else {
            $pill.addClass("is-disconnected");
            $txt.text("Disconnected");
        }
    }

    function formatElapsed(iso) {
        if (!iso) { return ""; }
        var diff = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
        var h = Math.floor(diff / 3600);
        var m = Math.floor((diff % 3600) / 60);
        var s = diff % 60;
        if (h > 0) { return h + "h " + m + "m"; }
        return m + "m " + (s < 10 ? "0" : "") + s + "s";
    }

    function statusMeta(st) {
        if (st === "AVAILABLE") { return { label: "Free", cls: "is-available" }; }
        if (st === "HELD") { return { label: "Held", cls: "is-held" }; }
        if (st === "OCCUPIED") { return { label: "Occupied", cls: "is-occupied" }; }
        if (st === "DEPARTURE_REQUESTED") { return { label: "Departing", cls: "is-departing" }; }
        if (st === "CLEANING") { return { label: "Cleaning", cls: "is-cleaning" }; }
        if (st === "RESERVED") { return { label: "Reserved", cls: "is-reserved" }; }
        return { label: st, cls: "" };
    }

    var currentFloorData = null;
    var activeFloorFilter = "ALL";
    var staffCaps = {};

    function hasCap(cap) {
        return !!(staffCaps[cap]);
    }

    function renderFloorData(data) {
        currentFloorData = data;
        var hadCaps = Object.keys(staffCaps).length > 0;
        staffCaps = {};
        (data.capabilities || []).forEach(function (c) { staffCaps[c] = true; });
        if (!hadCaps && Object.keys(staffCaps).length > 0) {
            lastOrdersSig = "";
            loadOrders();
        }
        var tables = data.tables || [];
        var avail = 0, occ = 0, held = 0, clean = 0;
        tables.forEach(function (t) {
            if (t.floor_status === "AVAILABLE") { avail++; }
            else if (t.floor_status === "HELD") { held++; }
            else if (t.floor_status === "CLEANING") { clean++; }
            else if (t.floor_status === "OCCUPIED" || t.floor_status === "DEPARTURE_REQUESTED") { occ++; }
        });
        $("#kpiAvailable").text(avail);
        $("#kpiOccupied").text(occ);
        $("#kpiHeld").text(held);
        $("#kpiCleaning").text(clean);
        $("#staffSmartSeatBtn").prop("disabled", !hasCap("seat"));

        var alerts = data.conflict_alerts || [];
        if (alerts.length) {
            $("#staffConflictBanner").html(
                '<strong><i class="fa fa-exclamation-triangle" aria-hidden="true"></i> Upcoming Booking Protection:</strong> ' +
                alerts.map(function (a) {
                    return esc((a.table_label || "Table") + " @ " + a.start_time + " (" + a.guest_count + "p · " + a.code + ")");
                }).join(" &middot; ")
            ).prop("hidden", false);
        } else {
            $("#staffConflictBanner").prop("hidden", true).empty();
        }

        // Quick-filtered 16-Table Floor Grid
        var filteredTables = tables.filter(function (t) {
            if (activeFloorFilter === "ALL") { return true; }
            if (activeFloorFilter === "RESERVED") {
                return t.floor_status === "RESERVED" || !!t.upcoming_warning;
            }
            return t.floor_status === activeFloorFilter;
        });

        $("#staffFloorGrid").html(filteredTables.length ? filteredTables.map(function (t) {
            var displayStatus = (t.floor_status === "AVAILABLE" && t.upcoming_warning) ? "RESERVED" : t.floor_status;
            var meta = statusMeta(displayStatus);
            var shortCode = t.table_label.replace("Table ", "T");
            var sess = t.active_session;
            var occupiedSince = sess && (sess.checked_in_at || (sess.status !== "HOLD" ? sess.started_at : null));
            var timerHtml = occupiedSince
                ? '<div class="staff_table_timer" data-started-at="' + esc(occupiedSince) + '"><i class="fa fa-clock-o" aria-hidden="true"></i> ' + formatElapsed(occupiedSince) + '</div>'
                : (sess && sess.status === "HOLD"
                    ? '<div class="staff_table_cap">' + (sess.held_by_payment ? 'Paid · Awaiting arrival' : '5m checkout hold') + '</div>'
                    : '');
            var conflictHtml = t.upcoming_warning
                ? '<span class="staff_conflict_tag">Res ' + esc(t.upcoming_warning.start_time) + ' (' + esc(t.upcoming_warning.guest_count) + 'p)</span>'
                : (t.has_upcoming_conflict ? '<span class="staff_conflict_tag">Booking Soon</span>' : '');
            var billHtml = (sess && sess.bill_summary && sess.bill_summary.order_count > 0)
                ? '<div class="staff_table_bill">' + sess.bill_summary.order_count + ' ord · ₹' + esc(sess.bill_summary.total_amount) + (Number(sess.bill_summary.unpaid_amount) > 0 ? ' <span class="text-danger">(Due ₹' + esc(sess.bill_summary.unpaid_amount) + ')</span>' : ' <span class="text-success">(Paid)</span>') + '</div>'
                : '';

            var actions = "";
            if (t.floor_status === "AVAILABLE" || t.floor_status === "RESERVED") {
                if (hasCap("seat")) {
                    actions = '<button type="button" class="bb_btn_primary btn-sm" data-seat-table="' + t.id + '" data-table-cap="' + t.capacity + '" data-table-label="' + esc(t.table_label) + '">Seat</button>';
                }
            } else if (t.floor_status === "HELD") {
                if (hasCap("check_in")) {
                    actions += '<button type="button" class="bb_btn_primary btn-sm" data-checkin-table="' + t.id + '">Check In</button>';
                }
                if (hasCap("seat")) {
                    actions += '<button type="button" class="bb_btn_secondary btn-sm" data-release-table="' + t.id + '">Release</button>';
                }
            } else if (t.floor_status === "OCCUPIED" || t.floor_status === "DEPARTURE_REQUESTED") {
                if (hasCap("seat")) {
                    actions += '<button type="button" class="admin_action_btn" data-regen-qr="' + t.id + '">New QR</button>';
                }
                if (hasCap("transfer")) {
                    actions += '<button type="button" class="admin_action_btn" data-transfer-table="' + t.id + '" data-table-label="' + esc(t.table_label) + '" data-guests="' + (sess ? sess.guest_count : 1) + '">Move</button>';
                }
                if (hasCap("seat") || hasCap("exception")) {
                    actions += '<button type="button" class="bb_btn_secondary btn-sm" data-release-table="' + t.id + '">Release</button>';
                }
            } else if (t.floor_status === "CLEANING" && hasCap("clean")) {
                actions = '<button type="button" class="bb_btn_primary btn-sm" data-clean-table="' + t.id + '">Mark Clean</button>';
            }

            return '' +
                '<article class="staff_table_card ' + meta.cls + '">' +
                '  <div class="staff_table_top">' +
                '    <strong>' + esc(shortCode) + '</strong>' +
                '    <span class="staff_status_pill">' + esc(meta.label) + '</span>' +
                '  </div>' +
                '  <div class="staff_table_cap">' + (sess ? esc(sess.guest_count) + '/' : '') + esc(t.capacity) + ' seats</div>' +
                conflictHtml +
                timerHtml +
                billHtml +
                '  <div class="staff_table_actions">' +
                actions +
                '    <button type="button" class="admin_action_btn" data-qr-table="' + t.id + '" title="Table QR"><i class="fa fa-qrcode" aria-hidden="true"></i></button>' +
                '  </div>' +
                '</article>';
        }).join("") : '<div class="text-muted py-4 text-center">No tables match this filter.</div>');

        // Cleaning Queue
        var cleaningTables = tables.filter(function (t) { return t.floor_status === "CLEANING"; });
        $("#staffCleaningQueue").html(
            cleaningTables.length
                ? cleaningTables.map(function (t) {
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div><strong>' + esc(t.table_label) + '</strong> <span class="text-muted">(' + t.capacity + ' seats)</span></div>' +
                        (hasCap("clean") ? '  <button type="button" class="bb_btn_primary btn-sm" data-clean-table="' + t.id + '">Mark Clean</button>' : '') +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No tables currently need cleaning.</span>'
        );

        // Today's Reservations (Check-In)
        var reservations = data.upcoming_reservations || [];
        $("#staffReservationsList").html(
            reservations.length
                ? reservations.map(function (r) {
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div>' +
                        '    <strong>' + esc(r.reservation_code) + ' · ' + esc(r.customer_name) + ' (' + r.guest_count + 'p)</strong>' +
                        '    <div class="text-muted" style="font-size:12.5px;">' + esc(r.table_label || "Auto-fit") + ' &middot; ' + esc(r.start_time) + '–' + esc(r.end_time) + ' &middot; ' + esc(r.status) + '</div>' +
                        '  </div>' +
                        (hasCap("reservations") ? '  <button type="button" class="bb_btn_primary btn-sm" data-checkin-res="' + r.id + '">Check In</button>' : '') +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No pending reservations for today.</span>'
        );

        // Recent Floor Activity History
        var activity = data.recent_activity || [];
        $("#staffActivityList").html(
            activity.length
                ? activity.slice(0, 12).map(function (a) {
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div>' +
                        '    <strong>' + esc(a.table_label) + ' · ' + esc(a.action) + '</strong>' +
                        '    <div class="text-muted" style="font-size:12px;">' + esc(a.summary) + ' &middot; ' + esc(a.actor) + '</div>' +
                        '  </div>' +
                        '  <span class="text-muted" style="font-size:11.5px;">' + formatElapsed(a.created_at) + ' ago</span>' +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No recent activity yet.</span>'
        );

        // Service Requests (New -> Accepted -> Resolved)
        var reqs = data.service_requests || [];
        $("#navRequestsCount").text(reqs.length).prop("hidden", reqs.length === 0);
        $("#staffRequestsList").html(
            reqs.length
                ? reqs.map(function (r) {
                    var statusText = r.status === "ACKNOWLEDGED" && r.handled_by_name
                        ? ("Accepted by " + r.handled_by_name)
                        : r.status;
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div>' +
                        '    <strong>' + esc(r.table__table_label) + ' — ' + esc(r.request_type) + '</strong>' +
                        '    <div class="text-muted" style="font-size:12.5px;">' + esc(r.note || r.dining_session__session_code) + ' &middot; <strong>' + esc(statusText) + '</strong></div>' +
                        '  </div>' +
                        '  <div class="d-flex" style="gap:6px;">' +
                        (r.status === "OPEN" && hasCap("requests") ? '<button type="button" class="admin_action_btn" data-ack-req="' + r.id + '">Accept</button>' : '') +
                        (hasCap("requests") ? '    <button type="button" class="bb_btn_primary btn-sm" data-resolve-req="' + r.id + '">Resolve</button>' : '') +
                        '  </div>' +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No open service requests.</span>'
        );

        // Waitlist with automatic 5-minute offer status & suggested table
        var wl = data.waitlist || [];
        $("#navWaitlistCount").text(wl.length).prop("hidden", wl.length === 0);
        $("#staffWaitlistList").html(
            wl.length
                ? wl.map(function (w) {
                    var eligible = tables.filter(function (t) {
                        return t.floor_status === "AVAILABLE" && t.capacity >= w.party_size && !t.has_upcoming_conflict;
                    });
                    var recTxt = w.status === "NOTIFIED" && w.assigned_table__table_label
                        ? ("Offered: " + w.assigned_table__table_label + " (5m window)")
                        : (eligible.length
                            ? ("Suggested: " + eligible[0].table_label + " (" + eligible[0].capacity + "p)")
                            : "Waiting for suitable table");
                    var canSeat = hasCap("waitlist") && (eligible.length > 0 || w.assigned_table_id);
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div>' +
                        '    <strong>' + esc(w.guest_name) + ' (' + esc(w.party_size) + 'p)</strong>' +
                        '    <div class="text-muted" style="font-size:12.5px;">' + esc(w.waitlist_code) + ' &middot; ' + esc(w.phone_no) + ' &middot; ' + esc(recTxt) + '</div>' +
                        '  </div>' +
                        '  <button type="button" class="bb_btn_primary btn-sm" data-seat-wl="' + w.id + '" ' + (canSeat ? '' : 'disabled') + '>Seat Now</button>' +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No guests on the waiting list.</span>'
        );
    }

    var isLoadingFloor = false;
    var isLoadingOrders = false;
    var isLoadingNotifs = false;

    function loadFloor() {
        if (isLoadingFloor) { return Promise.resolve(); }
        isLoadingFloor = true;
        return api("GET", "/api/v1/staff/floor/").then(function (data) {
            setConnectionState("live");
            var sig = JSON.stringify(data);
            if (sig !== lastFloorSig) {
                lastFloorSig = sig;
                renderFloorData(data);
            }
        }).catch(function () {
            failedPolls++;
            setConnectionState(failedPolls >= 3 ? "disconnected" : "reconnecting");
        }).finally(function () {
            isLoadingFloor = false;
        });
    }

    function renderOrderCard(o) {
        var mins = Math.max(0, Math.floor((Date.now() - new Date(o.created_at).getTime()) / 60000));
        var isDelayed = o.order_status === "PREPARING" && mins >= 12;
        var summary = (o.items || []).map(function (it) { return it.quantity + "× " + it.name; }).join(", ");
        var typeBadge = o.service_type === "DINE_IN"
            ? '<span class="staff_status_pill">Dine-In</span>'
            : '<span class="staff_status_pill is-held">Counter Pickup</span>';
        var payBadge = o.is_paid
            ? '<span class="text-success" style="font-size:12px;font-weight:600;">Paid</span>'
            : '<span class="text-warning" style="font-size:12px;font-weight:600;">' + esc(o.payment_method) + ' Pending</span>';
        var delayBadge = isDelayed ? ' <span class="text-danger" style="font-size:12px;font-weight:700;">Long waiting</span>' : '';
        var nextBtn = "";
        if (hasCap("orders")) {
            nextBtn = o.order_status === "PREPARING"
                ? '<button type="button" class="bb_btn_primary btn-sm" data-staff-order="' + o.id + '" data-next="READY">Mark Ready</button>'
                : '<button type="button" class="bb_btn_secondary btn-sm" data-staff-order="' + o.id + '" data-next="COMPLETED">Mark Served</button>';
        }
        return '' +
            '<div class="staff_queue_row' + (isDelayed ? ' is-delayed' : '') + '">' +
            '  <div>' +
            '    <strong>' + esc(o.order_number) + ' &middot; ' + esc(o.table_label) + '</strong> ' + typeBadge + delayBadge +
            '    <div class="text-muted" style="font-size:12.5px;">' + esc(summary) + ' &middot; ' + mins + 'm ago &middot; ' + payBadge + '</div>' +
            '  </div>' +
            nextBtn +
            '</div>';
    }

    function loadOrders() {
        if (isLoadingOrders) { return Promise.resolve(); }
        isLoadingOrders = true;
        return api("GET", "/api/v1/staff/orders/").then(function (orders) {
            var sig = JSON.stringify(orders);
            if (sig === lastOrdersSig) { return; }
            lastOrdersSig = sig;
            $("#navOrdersCount").text(orders.length).prop("hidden", orders.length === 0);
            var prep = orders.filter(function (o) { return o.order_status === "PREPARING"; });
            var ready = orders.filter(function (o) { return o.order_status === "READY"; });
            if (!orders.length) {
                $("#staffOrdersList").html('<span class="text-muted" style="font-size:13px;">No active kitchen orders.</span>');
                return;
            }
            var html = '';
            html += '<div class="staff_queue_group"><h3 class="h6 mb-2">Preparing (' + prep.length + ')</h3>' +
                (prep.length ? prep.map(renderOrderCard).join("") : '<span class="text-muted" style="font-size:12.5px;">None preparing.</span>') + '</div>';
            html += '<div class="staff_queue_group mt-3"><h3 class="h6 mb-2">Ready (' + ready.length + ')</h3>' +
                (ready.length ? ready.map(renderOrderCard).join("") : '<span class="text-muted" style="font-size:12.5px;">None ready.</span>') + '</div>';
            $("#staffOrdersList").html(html);
        }).catch(function () {}).finally(function () {
            isLoadingOrders = false;
        });
    }

    function loadNotifications() {
        if (isLoadingNotifs) { return Promise.resolve(); }
        isLoadingNotifs = true;
        return api("GET", "/api/v1/staff/notifications/").then(function (data) {
            var unread = Number((data && data.unread_count) || 0);
            $("#staffNotifBadge").text(unread).attr("data-count", unread);
            if (prevUnread !== null && unread > prevUnread) {
                var newest = items[0] || {};
                var chimeKind = (newest.title && newest.title.toLowerCase().indexOf("order") === -1) ? "request" : "order";
                playChime(chimeKind);
            }
            prevUnread = unread;
            var items = (data && data.results) || [];
            $("#staffNotifList").html(
                items.length
                    ? items.map(function (n) {
                        return '' +
                            '<div class="bb_notif_item ' + (n.is_read ? '' : 'is-unread') + '">' +
                            '  <strong>' + esc(n.title) + '</strong>' +
                            '  <div class="text-muted" style="font-size:12px;">' + esc(n.message) + '</div>' +
                            '</div>';
                    }).join("")
                    : '<p class="text-muted text-center py-2 mb-0" style="font-size:12.5px;">No alerts.</p>'
            ).prop("hidden", !items.length && false);
        }).catch(function () {}).finally(function () {
            isLoadingNotifs = false;
        });
    }

    function loadProfile() {
        return api("GET", "/api/v1/auth/session/").then(function (data) {
            if (data && data.staff) {
                $("#staffProfileBox").html(
                    '<p class="mb-1"><strong>Name:</strong> ' + esc(data.staff.full_name) + '</p>' +
                    '<p class="mb-1"><strong>Staff Code:</strong> ' + esc(data.staff.staff_code) + '</p>' +
                    '<p class="mb-1"><strong>Role:</strong> ' + esc(data.staff.role) + '</p>' +
                    '<p class="mb-0"><strong>Email:</strong> ' + esc(data.staff.email) + '</p>'
                );
            } else if (data && data.role === "admin") {
                $("#staffProfileBox").html('<p class="mb-0"><strong>Signed in as Cafe Administrator</strong></p>');
            }
        }).catch(function () {});
    }

    function showSessionQrModal(tableLabel, capacity, session) {
        if (!session || !session.session_qr_token) { return; }
        activeQrLabel = (tableLabel || "session").replace(/\s+/g, "_").toLowerCase() + "_" + (session.session_code || "live").toLowerCase();
        var qrUrl = getQrBaseOrigin() + "/menu/?session_qr=" + encodeURIComponent(session.session_qr_token);
        $("#staffQrTitle").text((tableLabel || "Table") + " · Session QR");
        $("#staffQrMeta").text((session.guest_count || capacity || 1) + " guest(s) · Scan on local Wi-Fi to order (no PIN required)");
        $("#staffQrUrlText").text(qrUrl);
        drawTableQrCanvas(document.getElementById("staffQrCanvas"), qrUrl);
        $("#staffQrOverlay").addClass("is-open");
    }

    // Tab navigation (syncs desktop sidebar & mobile bottom nav)
    $(document).on("click", "[data-staff-tab]", function () {
        var tab = $(this).attr("data-staff-tab");
        $("[data-staff-tab]").removeClass("is-active");
        $('[data-staff-tab="' + tab + '"]').addClass("is-active");
        $("[data-staff-panel]").prop("hidden", true).removeClass("is-active");
        $('[data-staff-panel="' + tab + '"]').prop("hidden", false).addClass("is-active");
    });

    $("#staffTopLogoutBtn").on("click", function () {
        $("#staffLogoutBtn").trigger("click");
    });

    $(document).on("click", "[data-staff-close]", function () {
        $(".bb_overlay").removeClass("is-open");
    });

    $("#staffSoundToggle").on("click", function () {
        soundEnabled = !soundEnabled;
        try { window.localStorage.setItem("bb_staff_sound", soundEnabled ? "1" : "0"); } catch (e) {}
        syncSoundBtn();
        if (soundEnabled) { playChime(); }
    });

    $("#staffNotifBellBtn").on("click", function () {
        var $dd = $("#staffNotifDropdown");
        var opening = $dd.prop("hidden");
        $dd.prop("hidden", !opening);
        if (opening && Number($("#staffNotifBadge").attr("data-count") || 0) > 0) {
            api("POST", "/api/v1/staff/notifications/read-all/").then(loadNotifications);
        }
    });

    $("#staffMarkAllReadBtn").on("click", function () {
        api("POST", "/api/v1/staff/notifications/read-all/").then(loadNotifications);
    });

    $("#staffRefreshBtn").on("click", function () {
        lastFloorSig = "";
        lastOrdersSig = "";
        loadFloor();
        loadOrders();
        loadNotifications();
        showStaffToast("Floor refreshed.");
    });

    $("#staffSmartSeatBtn").on("click", function () {
        var guests = Number($("#staffSmartGuests").val() || 1);
        api("POST", "/api/v1/staff/tables/smart-seat/", { guest_count: guests })
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showSessionQrModal(res.table_label, res.table_capacity, res);
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-floor-filter]", function () {
        activeFloorFilter = $(this).attr("data-floor-filter") || "ALL";
        $("[data-floor-filter]").removeClass("is-active");
        $(this).addClass("is-active");
        if (currentFloorData) { renderFloorData(currentFloorData); }
    });

    var pendingSeatTableId = null;
    $(document).on("click", "[data-seat-table]", function () {
        pendingSeatTableId = $(this).attr("data-seat-table");
        var cap = Number($(this).attr("data-table-cap") || 1);
        var label = $(this).attr("data-table-label") || "Table";
        $("#staffSeatTitle").text("Seat " + label);
        $("#staffSeatMeta").text("Table capacity: " + cap + " seat(s). Record actual party size.");
        var opts = "";
        for (var i = 1; i <= cap; i++) {
            opts += '<option value="' + i + '"' + (i === Math.min(2, cap) ? ' selected' : '') + '>' + i + (i === 1 ? ' Guest' : ' Guests') + '</option>';
        }
        $("#staffSeatGuestInput").html(opts);
        $("#staffSeatOverlay").addClass("is-open");
    });

    $("#staffSeatConfirmBtn").on("click", function () {
        if (!pendingSeatTableId) { return; }
        var guests = Number($("#staffSeatGuestInput").val() || 1);
        $("#staffSeatOverlay").removeClass("is-open");
        api("POST", "/api/v1/staff/tables/" + pendingSeatTableId + "/seat/", { guest_count: guests })
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showSessionQrModal(res.table_label, res.table_capacity, res);
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-checkin-table]", function () {
        var tid = $(this).attr("data-checkin-table");
        api("POST", "/api/v1/staff/tables/" + tid + "/check-in/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showStaffToast(res.table_label + " checked in.");
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    var pendingTransferFromId = null;
    $(document).on("click", "[data-transfer-table]", function () {
        pendingTransferFromId = Number($(this).attr("data-transfer-table"));
        var label = $(this).attr("data-table-label") || "Table";
        var guests = Number($(this).attr("data-guests") || 1);
        var eligible = (currentFloorData && currentFloorData.tables || []).filter(function (t) {
            return t.id !== pendingTransferFromId && t.floor_status === "AVAILABLE" && t.capacity >= guests && !t.has_upcoming_conflict;
        });
        if (!eligible.length) {
            showStaffToast("No available table fits " + guests + " guest(s) for transfer.");
            return;
        }
        $("#staffTransferMeta").text("Move " + label + " (" + guests + " guest(s)) to:");
        $("#staffTransferTargetSelect").html(eligible.map(function (t) {
            return '<option value="' + t.id + '">' + esc(t.table_label) + ' (' + t.capacity + ' seats)</option>';
        }).join(""));
        $("#staffTransferOverlay").addClass("is-open");
    });

    $("#staffTransferConfirmBtn").on("click", function () {
        var targetId = Number($("#staffTransferTargetSelect").val() || 0);
        if (!pendingTransferFromId || !targetId) { return; }
        $("#staffTransferOverlay").removeClass("is-open");
        api("POST", "/api/v1/staff/tables/" + pendingTransferFromId + "/transfer/", { to_table_id: targetId })
            .then(function () {
                lastFloorSig = "";
                loadFloor();
                showStaffToast("Table transferred.");
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-checkin-res]", function () {
        var rid = $(this).attr("data-checkin-res");
        api("POST", "/api/v1/staff/reservations/" + rid + "/check-in/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showSessionQrModal(res.table_label, res.table_capacity, res);
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-regen-qr]", function () {
        var tid = $(this).attr("data-regen-qr");
        api("POST", "/api/v1/staff/tables/" + tid + "/regenerate-qr/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showSessionQrModal(res.table_label, res.table_capacity, res);
                showStaffToast("Rotated session QR for " + res.table_label + ".");
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-release-table]", function () {
        var tid = $(this).attr("data-release-table");
        api("POST", "/api/v1/staff/tables/" + tid + "/release/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showStaffToast(res.table_label + " moved to cleaning.");
            })
            .catch(function (err) {
                if (hasCap("exception") && err.message && err.message.indexOf("unpaid") !== -1) {
                    if (window.confirm(err.message + "\n\nSupervisor Override: Force-close table anyway?")) {
                        api("POST", "/api/v1/staff/tables/" + tid + "/release/", { force_exception: true })
                            .then(function (res2) {
                                lastFloorSig = "";
                                loadFloor();
                                showStaffToast(res2.table_label + " closed via supervisor exception.");
                            })
                            .catch(function (err2) { showStaffToast(err2.message); });
                        return;
                    }
                }
                showStaffToast(err.message);
            });
    });

    $(document).on("click", "[data-clean-table]", function () {
        var tid = $(this).attr("data-clean-table");
        api("POST", "/api/v1/staff/tables/" + tid + "/mark-clean/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                if (res.suggested_waitlist) {
                    showStaffToast(res.table_label + " clean · Offered to " + res.suggested_waitlist.guest_name + " (5m window).");
                } else {
                    showStaffToast(res.table_label + " is now available.");
                }
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-ack-req]", function () {
        var rid = $(this).attr("data-ack-req");
        api("PATCH", "/api/v1/staff/service-requests/" + rid + "/", { status: "ACKNOWLEDGED" })
            .then(function () { lastFloorSig = ""; loadFloor(); })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-resolve-req]", function () {
        var rid = $(this).attr("data-resolve-req");
        api("PATCH", "/api/v1/staff/service-requests/" + rid + "/", { status: "RESOLVED" })
            .then(function () { lastFloorSig = ""; loadFloor(); showStaffToast("Request resolved."); })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-seat-wl]", function () {
        var wid = $(this).attr("data-seat-wl");
        api("POST", "/api/v1/staff/waitlist/" + wid + "/seat/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showSessionQrModal(res.session.table_label, res.session.table_capacity, res.session);
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-staff-order]", function () {
        var oid = $(this).attr("data-staff-order");
        var next = $(this).attr("data-next");
        api("PATCH", "/api/v1/staff/orders/" + oid + "/", { order_status: next })
            .then(function (res) {
                lastOrdersSig = "";
                loadOrders();
                showStaffToast(res.order_number + " marked " + res.order_status + ".");
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    var activeQrLabel = "table";
    function getQrBaseOrigin() {
        var cfg = document.getElementById("staffBootConfig");
        var customOrigin = cfg ? $.trim(cfg.getAttribute("data-qr-base-url") || "") : "";
        return (customOrigin || window.location.origin).replace(/\/+$/, "");
    }
    $(document).on("click", "[data-qr-table]", function () {
        var tid = Number($(this).attr("data-qr-table"));
        var tbl = currentFloorData && (currentFloorData.tables || []).find(function (x) { return x.id === tid; });
        if (!tbl) { return; }
        if (tbl.active_session && tbl.active_session.session_qr_token) {
            showSessionQrModal(tbl.table_label, tbl.capacity, tbl.active_session);
            return;
        }
        activeQrLabel = tbl.table_label.replace(/\s+/g, "_").toLowerCase() + "_id";
        var qrUrl = getQrBaseOrigin() + "/menu/?table_qr=" + encodeURIComponent(tbl.qr_token || "");
        $("#staffQrTitle").text(tbl.table_label + " · Table ID QR");
        $("#staffQrMeta").text(tbl.capacity + " seats · Identification only (seat guests to generate an ordering QR)");
        $("#staffQrUrlText").text(qrUrl);
        drawTableQrCanvas(document.getElementById("staffQrCanvas"), qrUrl);
        $("#staffQrOverlay").addClass("is-open");
    });

    $("#staffQrDownloadBtn").on("click", function () {
        var canvas = document.getElementById("staffQrCanvas");
        if (!canvas) { return; }
        var a = document.createElement("a");
        a.download = "bloom_bite_" + activeQrLabel + "_qr.png";
        a.href = canvas.toDataURL("image/png");
        a.click();
    });

    $("#staffQrPrintBtn").on("click", function () {
        window.print();
    });

    $("#staffLogoutBtn").on("click", function () {
        api("POST", "/api/v1/auth/logout/").then(function () {
            window.location.href = "/staff/login/";
        });
    });

    // Initial load + performance-conscious 10s poll + 1s lightweight elapsed timer tick
    loadFloor();
    loadOrders();
    loadNotifications();
    loadProfile();

    window.setInterval(function () {
        if (!document.hidden) {
            loadFloor();
            loadOrders();
            loadNotifications();
        }
    }, 10000);

    window.setInterval(function () {
        if (document.hidden) { return; }
        $(".staff_table_timer[data-started-at]").each(function () {
            $(this).html('<i class="fa fa-clock-o" aria-hidden="true"></i> ' + formatElapsed($(this).attr("data-started-at")));
        });
    }, 1000);
})();
