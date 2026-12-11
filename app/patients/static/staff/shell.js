// Progressive enhancement for the shell. Every page works without it; the server enforces every rule.

// Parts that only make sense with JS (show password, the shortcut setting) start hidden.
(function () {
    document.querySelectorAll("[data-needs-js]").forEach(function (el) { el.hidden = false; });
})();

function ssprStore(key, value) {
    // localStorage can be blocked (private windows, policy); every caller copes with null.
    try {
        if (value === undefined) return window.localStorage.getItem(key);
        window.localStorage.setItem(key, value);
    } catch (e) { return null; }
    return null;
}

// "/" moves focus to the patient search box unless the user is typing somewhere (spec 08 §3.3).
// It can be turned off on Your account, for screen reader and speech input users (WCAG 2.1.4).
(function () {
    var SETTING = "sspr.slashShortcut";
    // The setting lives in localStorage. Where storage is blocked it couldn't be turned off, so the
    // shortcut stays off there (WCAG 2.1.4).
    var canStore = false;
    try {
        window.localStorage.setItem("sspr.probe", "1");
        window.localStorage.removeItem("sspr.probe");
        canStore = true;
    } catch (e) { canStore = false; }
    var toggle = document.querySelector("[data-shortcut-toggle]");
    if (toggle) {
        toggle.checked = canStore && ssprStore(SETTING) !== "off";
        toggle.disabled = !canStore;
        toggle.addEventListener("change", function () { ssprStore(SETTING, toggle.checked ? "on" : "off"); });
    }
    var input = document.getElementById("appbar-find");
    if (!input || !canStore || ssprStore(SETTING) === "off") return;
    var hint = input.parentNode.querySelector("kbd");
    if (hint) hint.hidden = false;
    document.addEventListener("keydown", function (event) {
        if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
        if (ssprStore(SETTING) === "off") return;
        var target = event.target;
        if (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
        if (document.querySelector("dialog[open]")) return;
        event.preventDefault();
        input.focus();
    });
})();

// Error summary (spec 08 §4.6): when a form comes back with errors, move focus to the summary so
// screen reader and keyboard users start there. Without JS it is still the first thing in <main>.
(function () {
    var summary = document.getElementById("error-summary");
    if (summary) summary.focus();
})();

// Clinical context beside the visit note (screen 05): open on wide screens, a closed disclosure below 1200 px.
(function () {
    document.querySelectorAll("details[data-collapse-below]").forEach(function (el) {
        var width = Number(el.getAttribute("data-collapse-below"));
        if (window.innerWidth < width) el.open = false;
    });
})();

// Times: the server renders "13:40 UTC"; show the workstation's local time instead ("1:40 PM").
// data-local-format="relative" adds the date: "Today 1:40 PM" or "Dec 10, 2026 4:40 PM".
(function () {
    var format = { hour: "numeric", minute: "2-digit" };
    var dateFormat = { month: "short", day: "numeric", year: "numeric" };
    var today = new Date().toDateString();
    document.querySelectorAll("time[data-local-time]").forEach(function (el) {
        var seconds = Number(el.getAttribute("data-local-time"));
        if (!isFinite(seconds) || seconds <= 0) return;
        var moment = new Date(seconds * 1000);
        var time = moment.toLocaleTimeString([], format);
        if (el.getAttribute("data-local-format") === "relative") {
            var day = moment.toDateString() === today ? "Today" : moment.toLocaleDateString([], dateFormat);
            el.textContent = day + " " + time;
        } else {
            el.textContent = time;
        }
    });
})();

// Show password: a checkbox that switches its input between password and text.
(function () {
    document.querySelectorAll("[data-show-password]").forEach(function (box) {
        var input = document.getElementById(box.getAttribute("data-show-password"));
        if (!input) return;
        box.addEventListener("change", function () { input.type = box.checked ? "text" : "password"; });
    });
})();

// Hide patient data on this page at once: everything but the app bar (no patient data) and the idle
// dialog. The CSS rule wins over any display value, and the app bar search box is cleared and hidden.
function ssprConceal() {
    document.documentElement.classList.add("sspr-concealed");
    var find = document.getElementById("appbar-find");
    if (find) find.value = "";
}

// Pages the server shows only after a lock, a sign-out or an ended emergency tell the other tabs, so they
// act on what the server has done, not on a click that may still fail. A timestamp only, no patient data.
var SSPR_LOCK_KEY = "sspr.lockedAt";
var SSPR_END_KEY = "sspr.emergencyEnded";
var SSPR_TOUCH_KEY = "sspr.lastServerTouch";
(function () {
    var body = document.body;
    if (body.hasAttribute("data-broadcast-lock")) {
        try { window.localStorage.removeItem(SSPR_TOUCH_KEY); } catch (e) { /* storage blocked */ }
        ssprStore(SSPR_LOCK_KEY, String(Date.now()));
    }
    if (body.hasAttribute("data-broadcast-emergency-end")) ssprStore(SSPR_END_KEY, String(Date.now()));
    // This tab hides patient data as soon as Lock, Sign out or End emergency access is submitted.
    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (!form.querySelector) return;
        if (form.querySelector("input[name=action][value=lock]") || form.hasAttribute("data-sign-out")
                || form.hasAttribute("data-emergency-end")) ssprConceal();
    }, true);
})();

// Workstation time minus server time, in ms, from a data-server-now attribute (epoch seconds).
function ssprSkew(el) {
    var serverNow = Number(el && el.getAttribute("data-server-now"));
    return serverNow > 0 ? Date.now() - serverNow * 1000 : 0;
}

// Emergency access time left (spec 08 §9.2): the server renders it; this keeps it current each minute.
// At the deadline, or when access is ended in another tab, the chart is hidden and the page reloads so
// the server shows the "ended" page. A session has one emergency access at a time, so any "ended" counts.
(function () {
    var banner = document.querySelector("[data-emergency-handle]");
    var items = document.querySelectorAll("[data-countdown-until]");
    var ending = false;
    function end() {
        if (ending) return;
        ending = true;
        ssprConceal();
        // Reload once per page: each emergency chart load is an audited read, so never loop. If the server
        // still shows the chart after that one reload, the chart stays hidden with this note instead.
        var marker = "sspr.emergencyReload";
        var stamp = banner.getAttribute("data-emergency-handle") + "|" + location.pathname;
        var note = document.createElement("p");
        note.className = "concealed-note";
        note.setAttribute("role", "status");
        note.textContent = "Emergency access has ended. Patient information is hidden.";
        document.body.appendChild(note);
        if (document.body.hasAttribute("data-no-reload")) return;
        try {
            if (window.sessionStorage.getItem(marker) === stamp) return;
            window.sessionStorage.setItem(marker, stamp);
        } catch (e) { return; }
        window.location.reload();
    }
    // The skew is measured once, at load: measured again each tick, it would cancel the time that passed.
    var skews = [];
    items.forEach(function (el) { skews.push(ssprSkew(el)); });
    function update() {
        items.forEach(function (el, i) {
            var ms = Number(el.getAttribute("data-countdown-until")) * 1000 + skews[i] - Date.now();
            // A second's grace, so the server agrees the access has ended when the page reloads.
            if (banner && ms <= -1000) { end(); return; }
            var left = Math.max(0, Math.floor(ms / 60000));
            var hours = Math.floor(left / 60), minutes = left % 60;
            el.textContent = hours ? hours + " h " + minutes + " min" : minutes + " min";
        });
    }
    if (items.length) {
        update();
        window.setInterval(update, 1000);
    }
    if (!banner) return;
    var loadedAt = Date.now();
    window.addEventListener("storage", function (event) {
        if (event.key === SSPR_END_KEY && Number(event.newValue) > loadedAt) end();
    });
})();

// Idle lock (spec 08 §9.1, §4.11, screen 10a).
// The server locks a session 15 minutes after its last request. The deadline here is the same clock:
// the server's last activity (sent with the page, corrected for clock skew) or "Stay signed in" in any
// tab, shared through localStorage (a timestamp, no PHI). The lock and sign-in pages lock the other tabs.
// The absolute session limit (12 hours by default) ends the session whatever the activity.
// Typing alone sends no request, so it can't keep the server session open; the warning asks first.
// At the deadline the page is hidden at once, then replaced by the lock page.
(function () {
    var dialog = document.getElementById("idle-warning");
    if (!dialog || typeof dialog.showModal !== "function") return;
    var KEY = SSPR_TOUCH_KEY;
    var idleMs = Number(dialog.getAttribute("data-idle-seconds")) * 1000;
    var warnMs = Number(dialog.getAttribute("data-warning-seconds")) * 1000;
    var lockUrl = dialog.getAttribute("data-lock-url");
    var keepaliveUrl = dialog.getAttribute("data-keepalive-url");
    var stay = dialog.querySelector("[data-idle-stay]");
    var countdown = dialog.querySelector("[data-idle-countdown]");
    var deadlineText = dialog.querySelector("[data-idle-deadline]");
    var errorText = dialog.querySelector("[data-idle-error]");
    var csrf = dialog.querySelector("input[name=csrfmiddlewaretoken]");
    var lastActive = Number(dialog.getAttribute("data-last-active"));
    // The server's last activity in workstation time. Help and other pages that aren't activity send an
    // older time than the page load, so opening them doesn't move the deadline.
    var skew = ssprSkew(dialog);
    var loadedAt = lastActive > 0 ? lastActive * 1000 + skew : Date.now();
    var sessionEnds = Number(dialog.getAttribute("data-session-ends"));
    var endsAt = sessionEnds > 0 ? sessionEnds * 1000 + skew : Infinity;
    var returnFocus = null;
    var locking = false;
    var warningId = 0;   // a keepalive answer only updates the warning that sent it
    if (!(idleMs > 0) || !lockUrl || !keepaliveUrl) return;
    // A warning as long as the timeout would leave no idle time before it: shorten the warning, never drop
    // the lock, so short timeouts still conceal the page. Keep 20 seconds to respond where the timeout allows,
    // plus one 1-second check, since the dialog opens at the first check inside the window.
    if (!(warnMs < idleMs)) warnMs = Math.max(idleMs / 2, Math.min(21000, idleMs - 2000));

    function touched(now) {
        var stored = Number(ssprStore(KEY));
        return Math.max(loadedAt, isFinite(stored) ? stored : 0, now || 0);
    }
    function remember(now) { ssprStore(KEY, String(touched(now))); }
    remember(loadedAt);

    function lock() {
        if (locking) return;
        locking = true;
        ssprConceal();   // conceal first, then navigate
        if (dialog.open) dialog.close();
        window.location.replace(lockUrl);
    }

    function describe(ms) {
        var seconds = Math.max(0, Math.ceil(ms / 1000));
        if (seconds > 59) return "1 minute";
        return seconds + (seconds === 1 ? " second" : " seconds");
    }

    function open(deadline) {
        returnFocus = document.activeElement;
        warningId += 1;
        if (errorText) errorText.hidden = true;   // an error from an earlier warning no longer applies
        stay.disabled = false;
        if (deadlineText) {
            deadlineText.textContent = new Date(deadline).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
            deadlineText.parentNode.hidden = false;
        }
        dialog.showModal();
        stay.focus();
    }

    function close() {
        if (!dialog.open) return;
        dialog.close();
        if (returnFocus && typeof returnFocus.focus === "function" && document.contains(returnFocus)) returnFocus.focus();
        returnFocus = null;
    }

    function check() {
        if (locking) return;
        if (Date.now() >= endsAt) { lock(); return; }   // the server signs the session out
        var deadline = touched() + idleMs;
        var left = deadline - Date.now();
        if (left <= 0) { lock(); return; }
        if (left <= warnMs) {
            if (!dialog.open) open(deadline);
            countdown.textContent = describe(left);
        } else if (dialog.open) {
            close();   // another tab kept the session open
        }
    }

    // Esc must not extend the session: keep the dialog open.
    dialog.addEventListener("cancel", function (event) { event.preventDefault(); });

    stay.addEventListener("click", function () {
        var sentFor = warningId;
        stay.disabled = true;
        fetch(keepaliveUrl, {
            method: "POST", credentials: "same-origin", redirect: "manual", cache: "no-store",
            headers: { "X-CSRFToken": csrf ? csrf.value : "", "X-Requested-With": "fetch" },
        }).then(function (response) {
            // An answer for a warning that has closed changes nothing: the current warning, the deadline and the
            // cross-tab lock checks decide what happens next.
            if (sentFor !== warningId) return;
            if (response.status === 204) {
                loadedAt = Date.now();   // the server's activity is now, even if storage is blocked
                remember(loadedAt);
                if (errorText) errorText.hidden = true;
                close();
            } else {
                lock();   // already locked or signed out on the server
            }
        }).catch(function () {
            if (sentFor !== warningId) return;   // that warning has closed; don't disturb a newer one
            if (errorText) {
                errorText.textContent = "Couldn't reach the server. Check the connection and choose Stay signed in again.";
                errorText.hidden = false;
            }
        }).then(function () { if (sentFor === warningId) stay.disabled = false; });
    });

    function lockedElsewhere() {
        var at = Number(ssprStore(SSPR_LOCK_KEY));
        return isFinite(at) && at > loadedAt;
    }

    window.addEventListener("storage", function (event) {
        if (event.key === SSPR_LOCK_KEY && lockedElsewhere()) lock();
        else if (event.key === KEY) check();
    });
    window.addEventListener("pageshow", function (event) {
        // Restored from the back/forward cache: the timers were frozen, so look again now.
        if (event.persisted) { if (lockedElsewhere()) lock(); else check(); }
    });
    document.addEventListener("visibilitychange", function () {
        if (document.hidden) return;
        if (lockedElsewhere()) lock(); else check();
    });
    window.setInterval(check, 1000);
})();
