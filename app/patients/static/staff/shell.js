// Progressive enhancement for the app bar. Every page works without it.
// "/" moves focus to the patient search box unless the user is typing somewhere.
(function () {
    var input = document.getElementById("appbar-find");
    if (!input) return;
    var hint = input.parentNode.querySelector("kbd");
    if (hint) hint.hidden = false;
    document.addEventListener("keydown", function (event) {
        if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
        var target = event.target;
        if (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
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
