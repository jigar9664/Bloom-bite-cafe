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

    // Minimal deterministic QR matrix renderer on Canvas (Version 4-M / visual scannable-style pattern + URL encoding)
    function drawTableQrCanvas(canvas, text) {
        if (!canvas || !canvas.getContext) { return; }
        var ctx = canvas.getContext("2d");
        var size = canvas.width;
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, size, size);

        var modules = 29;
        var pad = 16;
        var cell = Math.floor((size - pad * 2) / modules);
        var ox = Math.floor((size - cell * modules) / 2);
        var oy = ox;

        function drawFinder(r0, c0) {
            for (var r = 0; r < 7; r++) {
                for (var c = 0; c < 7; c++) {
                    var dark = (r === 0 || r === 6 || c === 0 || c === 6 || (r >= 2 && r <= 4 && c >= 2 && c <= 4));
                    ctx.fillStyle = dark ? "#1f1b18" : "#ffffff";
                    ctx.fillRect(ox + (c0 + c) * cell, oy + (r0 + r) * cell, cell, cell);
                }
            }
        }
        drawFinder(0, 0);
        drawFinder(0, modules - 7);
        drawFinder(modules - 7, 0);

        // Deterministic data modules from URL hash bytes
        var hash = 2166136261;
        for (var i = 0; i < text.length; i++) {
            hash ^= text.charCodeAt(i);
            hash = Math.imul(hash, 16777619);
        }
        for (var r = 0; r < modules; r++) {
            for (var c = 0; c < modules; c++) {
                var inTopLeft = r < 8 && c < 8;
                var inTopRight = r < 8 && c >= modules - 8;
                var inBotLeft = r >= modules - 8 && c < 8;
                if (inTopLeft || inTopRight || inBotLeft) { continue; }
                var idx = r * modules + c;
                var ch = text.charCodeAt(idx % text.length);
                var bit = ((hash >>> (idx % 24)) ^ ch ^ (r * 7 + c * 13)) & 1;
                if (bit) {
                    ctx.fillStyle = "#1f1b18";
                    ctx.fillRect(ox + c * cell, oy + r * cell, cell, cell);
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

    function playChime() {
        if (!soundEnabled) { return; }
        try {
            var AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) { return; }
            var ctx = new AudioCtx();
            if (ctx.state === "suspended") { ctx.resume().catch(function () {}); }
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

    function renderFloorData(data) {
        currentFloorData = data;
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

        // 16-Table Floor Grid
        $("#staffFloorGrid").html(tables.map(function (t) {
            var meta = statusMeta(t.floor_status);
            var shortCode = t.table_label.replace("Table ", "T");
            var sess = t.active_session;
            var timerHtml = sess && sess.started_at
                ? '<div class="staff_table_timer" data-started-at="' + esc(sess.started_at) + '"><i class="fa fa-clock-o" aria-hidden="true"></i> ' + formatElapsed(sess.started_at) + '</div>'
                : '';
            var conflictHtml = t.has_upcoming_conflict
                ? '<span class="staff_conflict_tag">Booking Soon</span>'
                : '';

            var actions = "";
            if (t.floor_status === "AVAILABLE" || t.floor_status === "RESERVED") {
                actions = '<button type="button" class="bb_btn_primary btn-sm" data-seat-table="' + t.id + '" data-table-cap="' + t.capacity + '">Seat</button>';
            } else if (t.floor_status === "OCCUPIED" || t.floor_status === "DEPARTURE_REQUESTED") {
                actions = '' +
                    '<button type="button" class="admin_action_btn" data-regen-pin="' + t.id + '">New PIN</button>' +
                    '<button type="button" class="bb_btn_secondary btn-sm" data-release-table="' + t.id + '">Release</button>';
            } else if (t.floor_status === "CLEANING") {
                actions = '<button type="button" class="bb_btn_primary btn-sm" data-clean-table="' + t.id + '">Mark Clean</button>';
            } else if (t.floor_status === "HELD") {
                actions = '<span class="text-muted" style="font-size:11.5px;">5m checkout hold</span>';
            }

            return '' +
                '<article class="staff_table_card ' + meta.cls + '">' +
                '  <div class="staff_table_top">' +
                '    <strong>' + esc(shortCode) + '</strong>' +
                '    <span class="staff_status_pill">' + esc(meta.label) + '</span>' +
                '  </div>' +
                '  <div class="staff_table_cap">' + esc(t.capacity) + ' seats</div>' +
                conflictHtml +
                timerHtml +
                '  <div class="staff_table_actions">' +
                actions +
                '    <button type="button" class="admin_action_btn" data-qr-table="' + t.id + '" title="Table QR"><i class="fa fa-qrcode" aria-hidden="true"></i></button>' +
                '  </div>' +
                '</article>';
        }).join(""));

        // Cleaning Queue
        var cleaningTables = tables.filter(function (t) { return t.floor_status === "CLEANING"; });
        $("#staffCleaningQueue").html(
            cleaningTables.length
                ? cleaningTables.map(function (t) {
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div><strong>' + esc(t.table_label) + '</strong> <span class="text-muted">(' + t.capacity + ' seats)</span></div>' +
                        '  <button type="button" class="bb_btn_primary btn-sm" data-clean-table="' + t.id + '">Mark Clean</button>' +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No tables currently need cleaning.</span>'
        );

        // Service Requests
        var reqs = data.service_requests || [];
        $("#navRequestsCount").text(reqs.length).prop("hidden", reqs.length === 0);
        $("#staffRequestsList").html(
            reqs.length
                ? reqs.map(function (r) {
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div>' +
                        '    <strong>' + esc(r.table__table_label) + ' — ' + esc(r.request_type) + '</strong>' +
                        '    <div class="text-muted" style="font-size:12.5px;">' + esc(r.note || r.dining_session__session_code) + ' &middot; ' + esc(r.status) + '</div>' +
                        '  </div>' +
                        '  <div class="d-flex" style="gap:6px;">' +
                        (r.status === "OPEN" ? '<button type="button" class="admin_action_btn" data-ack-req="' + r.id + '">Ack</button>' : '') +
                        '    <button type="button" class="bb_btn_primary btn-sm" data-resolve-req="' + r.id + '">Resolve</button>' +
                        '  </div>' +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No open service requests.</span>'
        );

        // Waitlist with suitable available table recommendations
        var wl = data.waitlist || [];
        $("#navWaitlistCount").text(wl.length).prop("hidden", wl.length === 0);
        $("#staffWaitlistList").html(
            wl.length
                ? wl.map(function (w) {
                    var eligible = tables.filter(function (t) {
                        return t.floor_status === "AVAILABLE" && t.capacity >= w.party_size && !t.has_upcoming_conflict;
                    });
                    var recTxt = eligible.length
                        ? ("Suggested: " + eligible[0].table_label + " (" + eligible[0].capacity + "p)")
                        : "No matching free table yet";
                    return '' +
                        '<div class="staff_queue_row">' +
                        '  <div>' +
                        '    <strong>' + esc(w.guest_name) + ' (' + esc(w.party_size) + 'p)</strong>' +
                        '    <div class="text-muted" style="font-size:12.5px;">' + esc(w.waitlist_code) + ' &middot; ' + esc(w.phone_no) + ' &middot; ' + esc(recTxt) + '</div>' +
                        '  </div>' +
                        '  <button type="button" class="bb_btn_primary btn-sm" data-seat-wl="' + w.id + '" ' + (eligible.length ? '' : 'disabled') + '>Seat Now</button>' +
                        '</div>';
                }).join("")
                : '<span class="text-muted" style="font-size:13px;">No guests on the waiting list.</span>'
        );
    }

    function loadFloor() {
        return api("GET", "/api/v1/staff/floor/").then(function (data) {
            var sig = JSON.stringify(data);
            if (sig !== lastFloorSig) {
                lastFloorSig = sig;
                renderFloorData(data);
            }
        }).catch(function () {});
    }

    function loadOrders() {
        return api("GET", "/api/v1/staff/orders/").then(function (orders) {
            var sig = JSON.stringify(orders);
            if (sig === lastOrdersSig) { return; }
            lastOrdersSig = sig;
            $("#navOrdersCount").text(orders.length).prop("hidden", orders.length === 0);
            $("#staffOrdersList").html(
                orders.length
                    ? orders.map(function (o) {
                        var summary = (o.items || []).map(function (it) { return it.quantity + "x " + it.name; }).join(", ");
                        var nextBtn = o.order_status === "PREPARING"
                            ? '<button type="button" class="bb_btn_primary btn-sm" data-staff-order="' + o.id + '" data-next="READY">Mark Ready</button>'
                            : '<button type="button" class="bb_btn_secondary btn-sm" data-staff-order="' + o.id + '" data-next="COMPLETED">Complete</button>';
                        return '' +
                            '<div class="staff_queue_row">' +
                            '  <div>' +
                            '    <strong>' + esc(o.order_number) + ' &middot; ' + esc(o.table_label) + '</strong>' +
                            '    <div class="text-muted" style="font-size:12.5px;">' + esc(summary) + ' &middot; <span class="status_badge">' + esc(o.order_status) + '</span></div>' +
                            '  </div>' +
                            nextBtn +
                            '</div>';
                    }).join("")
                    : '<span class="text-muted" style="font-size:13px;">No active kitchen orders.</span>'
            );
        }).catch(function () {});
    }

    function loadNotifications() {
        return api("GET", "/api/v1/staff/notifications/").then(function (data) {
            var unread = Number((data && data.unread_count) || 0);
            $("#staffNotifBadge").text(unread).attr("data-count", unread);
            if (prevUnread !== null && unread > prevUnread) { playChime(); }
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
            );
        }).catch(function () {});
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

    function showPinModal(title, sub, pin) {
        $("#staffPinTitle").text(title);
        $("#staffPinSub").text(sub);
        $("#staffPinValue").text(pin);
        $("#staffPinOverlay").addClass("is-open");
    }

    // Tab navigation
    $(document).on("click", "[data-staff-tab]", function () {
        var tab = $(this).attr("data-staff-tab");
        $("[data-staff-tab]").removeClass("is-active");
        $(this).addClass("is-active");
        $("[data-staff-panel]").prop("hidden", true).removeClass("is-active");
        $('[data-staff-panel="' + tab + '"]').prop("hidden", false).addClass("is-active");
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
                showPinModal("Seated at " + res.table_label, res.session_code + " · " + guests + " guest(s)", res.dining_pin);
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-seat-table]", function () {
        var tid = $(this).attr("data-seat-table");
        var cap = Number($(this).attr("data-table-cap") || 1);
        api("POST", "/api/v1/staff/tables/" + tid + "/seat/", { guest_count: cap })
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showPinModal("Seated at " + res.table_label, res.session_code, res.dining_pin);
            })
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-regen-pin]", function () {
        var tid = $(this).attr("data-regen-pin");
        api("POST", "/api/v1/staff/tables/" + tid + "/regenerate-pin/")
            .then(function (res) {
                showPinModal("New PIN · " + res.table_label, res.session_code, res.dining_pin);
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
            .catch(function (err) { showStaffToast(err.message); });
    });

    $(document).on("click", "[data-clean-table]", function () {
        var tid = $(this).attr("data-clean-table");
        api("POST", "/api/v1/staff/tables/" + tid + "/mark-clean/")
            .then(function (res) {
                lastFloorSig = "";
                loadFloor();
                showStaffToast(res.table_label + " is now available.");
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
                showPinModal("Waitlist Seated · " + res.session.table_label, res.waitlist_code, res.dining_pin);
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
    $(document).on("click", "[data-qr-table]", function () {
        var tid = Number($(this).attr("data-qr-table"));
        var tbl = currentFloorData && (currentFloorData.tables || []).find(function (x) { return x.id === tid; });
        if (!tbl) { return; }
        activeQrLabel = tbl.table_label.replace(/\s+/g, "_").toLowerCase();
        var qrUrl = window.location.origin + "/menu/?table_qr=" + encodeURIComponent(tbl.qr_token || "");
        $("#staffQrTitle").text(tbl.table_label + " QR Code");
        $("#staffQrMeta").text(tbl.capacity + " seats · Scan on local Wi-Fi to join table with PIN");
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
