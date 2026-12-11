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
