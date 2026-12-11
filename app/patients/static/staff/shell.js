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
    var toggle = document.querySelector("[data-shortcut-toggle]");
    if (toggle) {
        toggle.checked = ssprStore(SETTING) !== "off";
        toggle.addEventListener("change", function () { ssprStore(SETTING, toggle.checked ? "on" : "off"); });
    }
    var input = document.getElementById("appbar-find");
    if (!input || ssprStore(SETTING) === "off") return;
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

// Emergency access time left (spec 08 §9.2): the server renders it; this keeps it current each minute.
(function () {
    var items = document.querySelectorAll("[data-countdown-until]");
    if (!items.length) return;
    function update() {
        items.forEach(function (el) {
            var left = Math.max(0, Math.floor((Number(el.getAttribute("data-countdown-until")) * 1000 - Date.now()) / 60000));
            var hours = Math.floor(left / 60), minutes = left % 60;
            el.textContent = hours ? hours + " h " + minutes + " min" : minutes + " min";
        });
    }
    update();
    window.setInterval(update, 30000);
})();

// Idle lock (spec 08 §9.1, §4.11, screen 10a).
// The server locks a session 15 minutes after its last request. The deadline here is the same clock:
// the last page load or "Stay signed in" in any tab, shared through localStorage (a timestamp, no PHI).
// Typing alone sends no request, so it can't keep the server session open; the warning asks first.
// At the deadline the page is hidden at once, then replaced by the lock page.
(function () {
    var dialog = document.getElementById("idle-warning");
    if (!dialog || typeof dialog.showModal !== "function") return;
    var KEY = "sspr.lastServerTouch";
    var idleMs = Number(dialog.getAttribute("data-idle-seconds")) * 1000;
    var warnMs = Number(dialog.getAttribute("data-warning-seconds")) * 1000;
    var lockUrl = dialog.getAttribute("data-lock-url");
    var keepaliveUrl = dialog.getAttribute("data-keepalive-url");
    var stay = dialog.querySelector("[data-idle-stay]");
    var countdown = dialog.querySelector("[data-idle-countdown]");
    var deadlineText = dialog.querySelector("[data-idle-deadline]");
    var csrf = dialog.querySelector("input[name=csrfmiddlewaretoken]");
    var loadedAt = Date.now();
    var returnFocus = null;
    var locking = false;
    if (!(idleMs > warnMs) || !lockUrl || !keepaliveUrl) return;

    function touched(now) {
        var stored = Number(ssprStore(KEY));
        return Math.max(loadedAt, isFinite(stored) ? stored : 0, now || 0);
    }
    function remember(now) { ssprStore(KEY, String(touched(now))); }
    remember(loadedAt);

    function lock() {
        if (locking) return;
        locking = true;
        // Conceal first: everything but the app bar (which shows no patient data).
        Array.prototype.forEach.call(document.body.children, function (el) {
            if (!el.classList.contains("appbar") && el !== dialog) el.hidden = true;
        });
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
        stay.disabled = true;
        fetch(keepaliveUrl, {
            method: "POST", credentials: "same-origin", redirect: "manual", cache: "no-store",
            headers: { "X-CSRFToken": csrf ? csrf.value : "", "X-Requested-With": "fetch" },
        }).then(function (response) {
            if (response.status === 204) {
                remember(Date.now());
                close();
            } else {
                lock();   // already locked or signed out on the server
            }
        }).catch(function () {
            countdown.textContent = describe(touched() + idleMs - Date.now()) + " (couldn't reach the server; try again)";
        }).then(function () { stay.disabled = false; });
    });

    window.addEventListener("storage", function (event) { if (event.key === KEY) check(); });
    window.addEventListener("pageshow", function (event) {
        // Restored from the back/forward cache: the timers were frozen, so look again now.
        if (event.persisted) check();
    });
    document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
    window.setInterval(check, 1000);
})();
