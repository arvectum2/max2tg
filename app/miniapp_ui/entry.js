"use strict";
(() => {
    const app = window.Telegram?.WebApp;
    const status = document.getElementById("status");
    const verify = document.getElementById("verify");
    const close = document.getElementById("close");
    const grants = new URLSearchParams(location.hash.slice(1)).getAll("m2tg_grant");
    const grant = grants.length === 1 ? grants[0] : "";
    const proof = app?.initData;
    if (!app || typeof app.ready !== "function" || typeof app.close !== "function") {
        status.textContent = "Открой окно из личного чата с ботом MAX2TG.";
        return;
    }
    app.ready();
    close.disabled = false;
    close.addEventListener("click", () => app.close());
    if (!/^[A-Za-z0-9_-]{43}$/.test(grant) || typeof proof !== "string" ||
        proof.length < 1 || proof.length > 16384) {
        status.textContent = "Приглашение недействительно. Вернись в меню бота.";
        return;
    }
    status.textContent = "Готово к проверке личности Telegram.";
    verify.disabled = false;
    let attempted = false;
    verify.addEventListener("click", async () => {
        if (attempted) return;
        attempted = true;
        verify.disabled = true;
        status.textContent = "Проверяем допуск…";
        try {
            const response = await fetch("/miniapp/redeem", {
                method: "POST", credentials: "omit", cache: "no-store",
                redirect: "error", referrerPolicy: "no-referrer",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({grant, initData: proof})
            });
            const result = await response.json();
            if (response.ok && result.status === "identity_verified" &&
                result.browser_launch_authorized === false) {
                status.textContent = "Личность подтверждена. Окно входа MAX пока не подключено.";
            } else {
                status.textContent = "Допуск не подтверждён. Открой новое приглашение в боте.";
            }
        } catch {
            status.textContent = "Проверка недоступна. Открой новое приглашение в боте.";
        }
    });
})();
