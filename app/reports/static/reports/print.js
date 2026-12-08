// "Print" buttons open the browser's print dialog, where staff can also save a PDF.
document.querySelectorAll("[data-print]").forEach((button) => {
    button.hidden = false;
    button.addEventListener("click", () => window.print());
});
