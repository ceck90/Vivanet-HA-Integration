const FEATURES = {
  turn_on: 128,
  turn_off: 256,
  volume_set: 4,
  volume_mute: 8,
  select_source: 2048,
  media_previous_track: 16,
  media_next_track: 32,
  media_play: 16384,
  media_pause: 1,
};

const LABELS = {
  en: {
    turn_on: "Turn on", turn_off: "Turn off", volume_set: "Volume",
    volume_mute: "Mute", select_source: "Source", media_previous_track: "Previous track",
    media_next_track: "Next track", media_play: "Play", media_pause: "Pause",
    missing: "Media player not found", error: "VivaNET command failed",
  },
  it: {
    turn_on: "Accendi", turn_off: "Spegni", volume_set: "Volume",
    volume_mute: "Silenzia", select_source: "Sorgente", media_previous_track: "Traccia precedente",
    media_next_track: "Traccia successiva", media_play: "Riproduci", media_pause: "Pausa",
    missing: "Lettore multimediale non trovato", error: "Comando VivaNET non riuscito",
  },
};

class VivaNetCard extends HTMLElement {
  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        [hidden] { display: none !important; }
        .content { padding: 16px; display: grid; gap: 12px; }
        .header, label { display: flex; align-items: center; gap: 8px; }
        .header { justify-content: space-between; }
        h2, p { margin: 0; overflow-wrap: anywhere; }
        h2 { font-size: 1.15rem; }
        .state, .metadata { color: var(--secondary-text-color); }
        .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
        button, select { font: inherit; color: inherit; background: var(--card-background-color);
          border: 1px solid var(--divider-color); border-radius: 8px; min-height: 36px; }
        button { min-width: 40px; padding: 0 8px; cursor: pointer; }
        input, select { min-width: 0; flex: 1; }
        input { accent-color: var(--primary-color); }
        button[aria-pressed="true"] { color: var(--primary-color); }
        .error { color: var(--error-color); }
      </style>
      <ha-card>
        <div class="content">
          <div class="header"><h2></h2><button type="button" class="power">&#x23FB;</button></div>
          <p class="state"></p>
          <p class="metadata" hidden></p>
          <label class="source" hidden><span></span><select></select></label>
          <div class="controls">
            <button type="button" data-service="media_previous_track">&#x23EE;</button>
            <button type="button" data-service="media_play">&#x25B6;</button>
            <button type="button" data-service="media_pause">&#x23F8;</button>
            <button type="button" data-service="media_next_track">&#x23ED;</button>
            <button type="button" data-service="volume_mute"></button>
          </div>
          <label class="volume" hidden><span></span>
            <input type="range" min="0" max="1" step="0.02">
          </label>
          <p class="error" role="alert" hidden></p>
        </div>
      </ha-card>`;
    this._heading = root.querySelector("h2");
    this._state = root.querySelector(".state");
    this._metadata = root.querySelector(".metadata");
    this._power = root.querySelector(".power");
    this._buttons = root.querySelectorAll("[data-service]");
    this._source = root.querySelector("select");
    this._volume = root.querySelector("input");
    this._error = root.querySelector(".error");
    this._power.onclick = () => this._call(this._power.dataset.service);
    for (const button of this._buttons) {
      button.onclick = () => this._call(button.dataset.service, button.dataset.service === "volume_mute"
        ? { is_volume_muted: button.getAttribute("aria-pressed") !== "true" }
        : {});
    }
    this._source.onchange = () => this._call("select_source", { source: this._source.value });
    this._volume.onchange = () => this._call("volume_set", { volume_level: this._volume.valueAsNumber });
  }

  setConfig(config) {
    if (typeof config.entity !== "string" || !/^media_player\.[a-z0-9_]+$/.test(config.entity)) {
      throw new Error("VivaNET Card requires a media_player entity.");
    }
    this._config = config;
    this._error.hidden = true;
    this._render();
  }

  set hass(hass) {
    const entity = this._config?.entity;
    const changed = this._hass?.states[entity] !== hass.states[entity] || this._hass?.language !== hass.language;
    this._hass = hass;
    if (changed) this._render();
  }

  getCardSize() {
    return 5;
  }

  get _labels() {
    return this._hass.language?.split("-")[0] === "it" ? LABELS.it : LABELS.en;
  }

  _render() {
    if (!this._config || !this._hass) return;
    const entity = this._hass.states[this._config.entity];
    const attrs = entity?.attributes ?? {};
    const labels = this._labels;
    const available = entity && !["unavailable", "unknown"].includes(entity.state);
    const active = available && entity.state !== "off";
    const supports = (service) => (attrs.supported_features & FEATURES[service]) !== 0;
    this._heading.textContent = this._config.name || attrs.friendly_name || this._config.entity;
    this._state.textContent = entity ? this._hass.formatEntityState(entity) : labels.missing;

    const metadata = active ? [...new Set([attrs.media_title || attrs.media_channel, attrs.media_album_name].filter(Boolean))] : [];
    this._metadata.textContent = metadata.join(" · ");
    this._metadata.hidden = !metadata.length;

    const power = active ? "turn_off" : "turn_on";
    this._power.dataset.service = power;
    this._power.hidden = !available || !supports(power);
    this._power.title = labels[power];
    this._power.setAttribute("aria-label", labels[power]);

    for (const button of this._buttons) {
      const service = button.dataset.service;
      button.hidden = !active || !supports(service);
      button.title = labels[service];
      button.setAttribute("aria-label", labels[service]);
      if (service === "volume_mute") {
        button.textContent = labels[service];
        button.setAttribute("aria-pressed", String(Boolean(attrs.is_volume_muted)));
      }
    }

    const sources = attrs.source_list ?? [];
    this._source.parentElement.hidden = !active || !supports("select_source") || !sources.length;
    this._source.previousElementSibling.textContent = labels.select_source;
    if (JSON.stringify(this._sources) !== JSON.stringify(sources)) {
      this._source.replaceChildren(...sources.map((source) => new Option(source, source)));
      this._sources = sources;
    }
    this._source.value = attrs.source ?? "";
    this._volume.parentElement.hidden = !active || !supports("volume_set") || attrs.volume_level == null;
    this._volume.previousElementSibling.textContent = labels.volume_set;
    if (this.shadowRoot.activeElement !== this._volume) this._volume.value = attrs.volume_level ?? 0;
  }

  async _call(service, data = {}) {
    this._error.hidden = true;
    try {
      await this._hass.callService("media_player", service, {
        entity_id: this._config.entity,
        ...data,
      });
    } catch (error) {
      this._error.textContent = `${this._labels.error}: ${error.message ?? error}`;
      this._error.hidden = false;
      if (service === "volume_set") this._volume.value = this._hass.states[this._config.entity]?.attributes.volume_level ?? 0;
      this._render();
    }
  }
}

if (!customElements.get("vivanet-card")) {
  customElements.define("vivanet-card", VivaNetCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "vivanet-card", name: "VivaNET Card", description: "VivaNET media player controls",
  });
}
