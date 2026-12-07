const copyButton = document.getElementById("copy-password");
const temporaryPassword = document.getElementById("temporary-password");
const copyStatus = document.getElementById("copy-status");

if (navigator.clipboard?.writeText && copyButton && temporaryPassword && copyStatus) {
    copyButton.hidden = false;
    copyButton.addEventListener("click", async () => {
        try {
            await navigator.clipboard.writeText(temporaryPassword.textContent);
            copyStatus.textContent = "Copied.";
        } catch {
            copyStatus.textContent = "Select the password to copy it.";
        }
    });
}
