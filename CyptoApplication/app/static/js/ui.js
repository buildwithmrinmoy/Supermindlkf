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

  // Short explanations behind the "?" buttons.
  HELP: {
    cooldown: ["Wait after trade", "After a trade closes, the bot waits this many seconds before it opens the next one. It stops the bot from jumping straight back in. 0 means no wait. Manual orders are not affected."],
    losses: ["Max losses in a row", "After this many losing trades in a row, the bot stops opening new trades until you reset the counter on the Strategy Bot page. One clear profit also sets it back to 0."],
    exit: ["Exit mode", "Take-Profit Only: the bot closes a trade once profit is more than the fees to open and close it. There is no stop loss, so a losing trade stays open until you close it or it is liquidated.\n\nProfit + Stop Loss: it also closes the trade when the loss goes past the same amount."],
    dryrun: ["Dry-Run mode", "Dry-Run uses live prices but places no real order, so no real money is used. Turn it off to trade with real money on Niyam. You will be asked to confirm first."],
    score: ["Bot Signal Score", "The bot checks four things: trend (2 points), momentum, place in the 24-hour range, and funding rate (1 point each).\n\nIt buys only when buy has at least 4 of 5 points and sell has 1 or fewer, and the other way round to sell. Otherwise it does nothing, shown as HOLD. The safety limits on very high or very low prices can also block a trade."],
  },

  help(key) {
    const [title, text] = this.HELP[key];
    return this.confirm({ title, message: text, confirmText: "Got it", cancelText: null });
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
          ${cancelText ? '<button type="button" class="btn btn-outline" data-act="cancel" autofocus></button>' : ""}
          <button type="button" class="btn ${danger ? "btn-kite" : "btn-primary"}" data-act="ok"></button>
        </div>`;
      dlg.querySelector(".kd-title").textContent = title;
      dlg.querySelector(".kd-text").textContent = message;
      if (cancelText) dlg.querySelector('[data-act="cancel"]').textContent = cancelText;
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

document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-help]");
  if (btn) NiyamUI.help(btn.dataset.help);
});
