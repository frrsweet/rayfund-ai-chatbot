(function () {
  var script = document.currentScript;
  var base = (script.dataset.api || new URL(script.src, location.href).origin).replace(/\/+$/, "");
  var bottom = parseInt(script.dataset.bottom || "20", 10) || 20;
  var title = script.dataset.title || "Чат с фондом «РЭЙ»";

  var css = [
    ":host{all:initial}",
    "*{box-sizing:border-box}",
    ".fab{width:58px;height:58px;border-radius:50%;border:0;background:#214934;color:#efce69;cursor:pointer;display:flex;align-items:center;justify-content:center;box-shadow:0 6px 20px rgba(32,58,48,.35)}",
    ".fab:hover{background:#2b5b43}",
    ".fab:focus-visible{outline:3px solid #ba8b26;outline-offset:3px}",
    ".fab svg{width:28px;height:28px}",
    ".fab .x{display:none}",
    ".fab.open .chat{display:none}",
    ".fab.open .x{display:block}",
    ".panel{position:absolute;right:0;bottom:70px;width:380px;max-width:calc(100vw - 24px);height:620px;max-height:calc(100vh - " + (bottom + 90) + "px);background:#fffefa;border:1px solid #d4dbcf;border-radius:16px;box-shadow:0 16px 48px rgba(32,58,48,.3);overflow:hidden;display:none}",
    ".panel.open{display:block}",
    "iframe{width:100%;height:100%;border:0;display:block}",
    "@media (max-width:480px){.panel{position:fixed;left:8px;right:8px;top:8px;bottom:" + (bottom + 70) + "px;width:auto;max-width:none;height:auto;max-height:none}}",
    "@media (prefers-reduced-motion:no-preference){.panel.open{animation:rise .18s ease-out}@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}}"
  ].join("");

  var markup =
    '<div class="panel" role="dialog"><iframe></iframe></div>' +
    '<button class="fab" type="button" aria-expanded="false">' +
    '<svg class="chat" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/></svg>' +
    '<svg class="x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>' +
    "</button>";

  var host = document.createElement("div");
  host.style.cssText = "position:fixed;right:20px;bottom:" + bottom + "px;z-index:2147483000";
  var root = host.attachShadow({ mode: "open" });
  root.innerHTML = "<style>" + css + "</style>" + markup;
  document.body.appendChild(host);

  var panel = root.querySelector(".panel");
  var frame = root.querySelector("iframe");
  var fab = root.querySelector(".fab");
  panel.setAttribute("aria-label", title);
  frame.title = title;

  function toggle(open) {
    var willOpen = typeof open === "boolean" ? open : !panel.classList.contains("open");
    if (willOpen && !frame.getAttribute("src")) frame.src = base + "/?embed=1";
    panel.classList.toggle("open", willOpen);
    fab.classList.toggle("open", willOpen);
    fab.setAttribute("aria-expanded", String(willOpen));
    fab.setAttribute("aria-label", willOpen ? "Закрыть чат" : "Открыть чат");
  }

  fab.setAttribute("aria-label", "Открыть чат");
  fab.addEventListener("click", function () {
    toggle();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && panel.classList.contains("open")) toggle(false);
  });
})();
