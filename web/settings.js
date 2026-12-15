import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const endpoint = "/wavespeed-image-edit/config";

// A custom setting keeps the secret out of ComfyUI's general settings and workflow JSON.
function keyControl() {
    const form = document.createElement("form");
    form.style.cssText = "display:flex;align-items:center;gap:8px;flex-wrap:wrap";
    const input = document.createElement("input");
    input.type = "password";
    input.autocomplete = "new-password";
    input.setAttribute("aria-label", "WaveSpeed API Key");
    input.style.cssText = "padding:7px;border-radius:6px;background:var(--comfy-input-bg);color:var(--input-text)";
    const save = document.createElement("button");
    save.type = "submit";
    save.textContent = "Save";
    const clear = document.createElement("button");
    clear.type = "button";
    clear.textContent = "Clear";
    const message = document.createElement("span");
    message.setAttribute("role", "status");
    form.append(input, save, clear, message);

    async function refresh(key) {
        input.disabled = save.disabled = clear.disabled = true;
        try {
            const response = await api.fetchApi(endpoint, key === undefined ? {} : {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ api_key: key }),
            });
            if (!response.ok) throw new Error();
            const { configured, environment } = await response.json();
            input.value = "";
            input.placeholder = environment ? "Using environment key" : configured ? "Key saved" : "Paste API key";
            input.disabled = save.disabled = Boolean(environment);
            clear.disabled = !configured || Boolean(environment);
            message.textContent = key === undefined ? "" : key ? "Saved" : "Cleared";
        } catch {
            input.disabled = save.disabled = false;
            message.textContent = "Check config.json and server permissions.";
        }
    }

    form.onsubmit = (event) => {
        event.preventDefault();
        if (input.value.trim()) refresh(input.value.trim());
    };
    clear.onclick = () => refresh("");
    refresh();
    return form;
}

app.registerExtension({
    name: "WaveSpeedImageEdit.Settings",
    setup() {
        // All extensions are registered before setup. Let the official pack own the shared setting.
        if (app.extensions.some((extension) => extension.name === "WaveSpeed.Settings")) return;
        app.ui.settings.addSetting({
            id: "WaveSpeed.ApiKey",
            name: "WaveSpeed API Key",
            type: keyControl,
            defaultValue: "",
            tooltip: "Create a key at wavespeed.ai/accesskey. Saved on the ComfyUI server for all workflows.",
        });
    },
});
