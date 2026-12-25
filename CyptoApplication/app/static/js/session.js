// Locks the portal after the user has been idle. Background polling never counts as activity.

(() => {
  const limitSec = Number(document.body.dataset.pinIdleSeconds || 0);
  if (!limitSec) return;

  const WARN_SEC = 30;
  const PING_EVERY_MS = 30000;
  const ACTIVE_KEY = "niyam_last_activity";
  const LOCK_KEY = "niyam_locked_at";
  let lastPing = Date.now();
  let lastWrite = 0;
  let warning = null;
  let leaving = false;

  const lastActivity = () => Number(localStorage.getItem(ACTIVE_KEY) || 0);

  // The server just accepted this page load, so the idle clock starts now.
  localStorage.setItem(ACTIVE_KEY, String(Date.now()));

  function goToPin() {
    if (leaving) return;
    leaving = true;
    window.location.href = NiyamPortal.pinUrl();
  }

  async function lock() {
    if (leaving) return;
    localStorage.setItem(LOCK_KEY, String(Date.now()));
    try {
      await fetch("/api/auth/lock", { method: "POST" });
    } catch (_) {}
    goToPin();
  }

  async function ping() {
    lastPing = Date.now();
    try {
      const res = await fetch("/api/auth/activity", { method: "POST" });
      if (res.status === 423 || res.status === 401) goToPin();
    } catch (_) {
      lastPing = 0; // offline: try again on the next tick
    }
  }

  function onInput(e) {
    if (!e.isTrusted || leaving) return;
    // Browsers can send a move event when the page redraws under a still pointer.
    if (e.type === "pointermove" && !e.movementX && !e.movementY) return;
    const now = Date.now();
    if (now - lastWrite < 1000) return;
    // Returning after the limit must not revive an expired session.
    if (now - lastActivity() >= limitSec * 1000) return void lock();
    lastWrite = now;
    localStorage.setItem(ACTIVE_KEY, String(now));
    if (warning) hideWarning();
  }

  function showWarning() {
    warning = document.createElement("div");
    warning.className = "idle-warning";
    warning.setAttribute("role", "alert");
    warning.innerHTML = `<div><strong>Still there?</strong> PIN lock in <span class="num" id="idleLeft"></span>s</div>
      <button type="button" class="btn btn-primary btn-sm">Stay unlocked</button>`;
    // Inside an open dialog the page behind is inert, so the notice must live in the dialog.
    (document.querySelector("dialog[open]") || document.body).appendChild(warning);
  }

  function hideWarning() {
    warning.remove();
    warning = null;
  }

  function tick() {
    if (leaving) return;
    const left = Math.ceil(limitSec - (Date.now() - lastActivity()) / 1000);
    if (left <= 0) return void lock();
    if (left <= WARN_SEC) {
      if (!warning || !warning.isConnected) showWarning();
      warning.querySelector("#idleLeft").textContent = String(left);
    } else if (warning) {
      hideWarning();
    }
    if (lastActivity() > lastPing && Date.now() - lastPing >= PING_EVERY_MS) ping();
  }

  ["pointerdown", "pointermove", "keydown", "touchstart", "wheel"].forEach((name) =>
    window.addEventListener(name, onInput, { passive: true, capture: true })
  );
  window.addEventListener("storage", (e) => {
    if (e.key === LOCK_KEY) goToPin();
  });
  document.addEventListener("visibilitychange", tick);
  setInterval(tick, 1000);
})();
