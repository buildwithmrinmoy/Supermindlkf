// Shared dialogs and toasts. Native <dialog> gives focus trapping, Esc and inert background.

window.NiyamUI = {
  toast(message, type = "info") {
    let box = document.getElementById("toastBox");
    if (!box) {
      box = document.createElement("div");
      box.id = "toastBox";
      box.className = "toast-box";
      box.setAttribute("role", "status");
      box.setAttribute("aria-live", "polite");
      document.body.appendChild(box);
    }
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    el.textContent = message;
    el.addEventListener("click", () => el.remove());
    box.appendChild(el);
    setTimeout(() => el.remove(), type === "error" ? 9000 : 4500);
  },

  // Resolves true only when the user presses the confirm button.
  confirm({ title, message, confirmText = "Confirm", cancelText = "Cancel", danger = false }) {
    return new Promise((resolve) => {
      const dlg = document.createElement("dialog");
      dlg.className = "kite-dialog kite-dialog-sm";
      dlg.setAttribute("aria-labelledby", "confirmTitle");
      dlg.innerHTML = `
        <div class="kd-body">
          <h3 id="confirmTitle" class="kd-title"></h3>
          <p class="kd-text"></p>
        </div>
        <div class="kd-actions">
          <button type="button" class="btn btn-outline" data-act="cancel" autofocus></button>
          <button type="button" class="btn ${danger ? "btn-kite" : "btn-primary"}" data-act="ok"></button>
        </div>`;
      dlg.querySelector(".kd-title").textContent = title;
      dlg.querySelector(".kd-text").textContent = message;
      dlg.querySelector('[data-act="cancel"]').textContent = cancelText;
      dlg.querySelector('[data-act="ok"]').textContent = confirmText;
      let ok = false;
      dlg.addEventListener("click", (e) => {
        const act = e.target.dataset ? e.target.dataset.act : null;
        if (act) {
          ok = act === "ok";
          dlg.close();
        }
      });
      dlg.addEventListener("close", () => {
        dlg.remove();
        resolve(ok);
      });
      document.body.appendChild(dlg);
      dlg.showModal();
    });
  },
};
