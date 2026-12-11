"use strict";
const el = id => document.getElementById(id);
if (new URLSearchParams(location.search).has("embed")) document.documentElement.classList.add("embed");

function makeId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
}

let session = null;
try { session = sessionStorage.getItem("rayfund.dialog"); } catch (e) { session = null; }
if (!session) {
  session = makeId();
  try { sessionStorage.setItem("rayfund.dialog", session); } catch (e) { session = session; }
}
let view = null;
let busy = false;
let lastPrompt = "";
let pendingRetry = null; // {command, echo} — заявка, ждущая решения капчи
let recaptchaReady = null; // Promise, загружающий api.js один раз

function loadRecaptchaScript() {
  if (recaptchaReady) return recaptchaReady;
  recaptchaReady = new Promise(resolve => {
    window.__rayfundCaptchaLoaded = resolve;
    if (window.grecaptcha && window.grecaptcha.render) return resolve();
    const script = document.createElement("script");
    script.src = "https://www.google.com/recaptcha/api.js?onload=__rayfundCaptchaLoaded&render=explicit";
    script.async = true;
    script.defer = true;
    document.head.appendChild(script);
  });
  return recaptchaReady;
}

async function showCaptcha(siteKey) {
  const box = el("captchaBox");
  const wrap = el("captcha");
  if (!box || !wrap || !siteKey) {
    el("error").textContent = "Нужна проверка «не робот», но на сервере не настроен ключ reCAPTCHA.";
    return;
  }
  await loadRecaptchaScript();
  box.innerHTML = "";
  wrap.hidden = false;
  window.grecaptcha.render(box, {
    sitekey: siteKey,
    callback: token => {
      wrap.hidden = true;
      const retry = pendingRetry;
      pendingRetry = null;
      if (retry) send(retry.command, retry.echo, token);
    },
  });
}

function message(text, own = false) {
  const bubble = document.createElement("div");
  bubble.className = own ? "bubble own" : "bubble";
  bubble.setAttribute("aria-label", own ? "Ваш ответ" : "Фонд РЭЙ");
  if (own) {
    bubble.textContent = text;
  } else {
    for (const part of text.split(/(https?:\/\/[^\s<>()]+)/g)) {
      if (!/^https?:\/\//.test(part)) {
        bubble.append(part);
        continue;
      }
      const href = part.replace(/[.,!?;:]+$/, "");
      const a = document.createElement("a");
      a.href = href;
      a.textContent = href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      bubble.append(a, part.slice(href.length));
    }
  }
  el("conversation").append(bubble);
  el("conversation").scrollTop = el("conversation").scrollHeight;
}

function buttons(id, options) {
  const group = el(id);
  group.replaceChildren();
  for (const {title, ...command} of options) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = title;
    b.onclick = () => send(command, title);
    group.append(b);
  }
}

function input(label, key, type) {
  const wrapper = document.createElement("label");
  wrapper.textContent = label;
  const field = document.createElement(type === "textarea" ? "textarea" : "input");
  field.name = key;
  field.required = true;
  if (type === "textarea") field.rows = 2;
  else field.type = type;
  if (type === "number") { field.min = 0; field.step = 1; }
  wrapper.append(field);
  el("inputs").append(wrapper);
}

function render(next, echo) {
  const promptKey = JSON.stringify([next.intent, next.step, next.reply]);
  const repeat = next.error && promptKey === lastPrompt;
  if (echo && !next.error) message(echo, true);
  if (!repeat) message(next.reply);
  lastPrompt = promptKey;
  view = next;
  el("path").textContent = [next.section, next.title].filter(Boolean).join("  ›  ");
  el("error").textContent = next.error || "";
  buttons("options", next.options);
  buttons("actions", next.actions);
  // Retain the editable value when the server asks for a correction.
  if (repeat) return;
  const kind = next.input;
  el("inputs").replaceChildren();
  const free = ["menu", "text", "name", "integer", "email", "url"].includes(kind);
  el("response").hidden = !free;
  if (kind === "name") {
    input("Фамилия", "surname", "text");
    input("Имя", "first_name", "text");
  } else if (free) {
    const types = {email: "email", integer: "number", url: "url", text: "textarea"};
    input(kind === "menu" ? "Или напишите свой вопрос" : "Ваш ответ", "text", types[kind] || "text");
  }
}

async function send(command, echo = "", captchaToken = "") {
  if (busy) return;
  busy = true;
  document.querySelectorAll("button").forEach(b => b.disabled = true);
  try {
    const body = {session_id: session, ...command};
    if (view) body.revision = view.revision;
    if (captchaToken) body.captcha_token = captchaToken;
    const res = await fetch("/api/chat", {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const next = await res.json();
    if (!res.ok) {
      if (next.captcha_required) {
        pendingRetry = {command, echo};
        el("error").textContent = next.error || "Подтвердите, что вы не робот.";
        await showCaptcha(next.site_key);
        return;
      }
      throw new Error(next.error || "Сервер не смог обработать ответ.");
    }
    render(next, echo);
  } catch (err) {
    el("error").textContent = err instanceof TypeError
      ? "Связь с локальным ботом прервалась. Проверьте, запущен ли он, и повторите попытку."
      : err.message;
    if (!view) buttons("options", [{title: "Повторить", action: "resume"}]);
  } finally {
    busy = false;
    document.querySelectorAll("button").forEach(b => b.disabled = false);
  }
}

el("response").addEventListener("submit", event => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(event.target));
  if (view.input === "name") send({name: values}, values.surname + " " + values.first_name);
  else send({text: values.text}, values.text);
});
send({action: "resume"});
