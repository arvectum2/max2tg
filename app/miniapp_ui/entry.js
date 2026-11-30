"use strict";
(() => {
    const app = window.Telegram?.WebApp;
    const status = document.getElementById("status");
    const verify = document.getElementById("verify");
    const close = document.getElementById("close");
    const refresh = document.getElementById("refresh");
    const cancel = document.getElementById("cancel");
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
    let busy = false;
    let waiting = false;
    let checking = false;
    function controls() {
        refresh.hidden = !checking;
        refresh.disabled = !checking || busy;
        cancel.hidden = !waiting;
        cancel.disabled = !waiting || busy;
    }
    async function request(action) {
        if (busy) return;
        busy = true; controls();
        status.textContent = action === "cancel" ? "Отменяем заявку…" : "Проверяем допуск…";
        try {
            const response = await fetch("/miniapp/" + action, {
                method: "POST", credentials: "omit", cache: "no-store",
                redirect: "error", referrerPolicy: "no-referrer",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify({grant, initData: proof})
            });
            const result = await response.json();
            if (!response.ok || result.status !== "identity_verified" ||
                result.browser_launch_authorized !== false ||
                !["NONE","RESERVED","STOPPING","RETIRED"].includes(result.window_state)) {
                waiting = false; checking = false;
                status.textContent = "Допуск не подтверждён. Открой новое приглашение в боте.";
            } else if (result.request_state === "CANCELLED") {
                waiting = false;
                checking = result.window_state === "RESERVED" || result.window_state === "STOPPING";
                status.textContent = checking
                    ? "Заявка отменена. Закрытие окна ещё не подтверждено."
                    : "Заявка отменена. Вернись в меню бота.";
            } else if (result.request_state === "WAITING" && action !== "cancel") {
                waiting = true; checking = true;
                const label = {
                    NONE: "Заявка ожидает подключения.",
                    RESERVED: "Окно зарезервировано. Запуск браузера ещё не подтверждён.",
                    STOPPING: "Закрытие окна ещё не подтверждено.",
                    RETIRED: "Резервирование завершено."
                }[result.window_state];
                status.textContent = "Личность подтверждена. " + label + " Окно входа MAX пока не подключено.";
            } else {
                waiting = false; checking = false;
                status.textContent = "Допуск не подтверждён. Открой новое приглашение в боте.";
            }
        } catch {
            waiting = false; checking = false;
            status.textContent = "Проверка недоступна. Открой новое приглашение в боте.";
        } finally {
            busy = false; controls();
        }
    }
    verify.addEventListener("click", async () => {
        if (attempted) return;
        attempted = true; verify.disabled = true;
        await request("redeem");
    });
    refresh.addEventListener("click", async () => {
        if (checking && !busy) await request("status");
    });
    cancel.addEventListener("click", async () => {
        if (waiting && !busy) await request("cancel");
    });
})();
