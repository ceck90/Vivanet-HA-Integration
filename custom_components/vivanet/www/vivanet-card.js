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

const PLAYER_SOURCES = new Set(["Bluetooth", "USB MP3"]);
const RADIO_SOURCES = new Set(["FM Radio", "DAB/DAB+ Radio"]);
const RADIO_PRESETS = [1, 2, 3, 4, 5, 6];

const LABELS = {
  en: {
    power: "Power", turn_on: "Turn on", turn_off: "Turn off", volume_set: "Volume",
    volume_mute: "Mute", select_source: "Source", media_previous_track: "Previous track",
    media_next_track: "Next track", media_play: "Play", media_pause: "Pause",
    previous_station: "Previous station", next_station: "Next station",
    preset: "Memory",
    missing: "Media player not found", error: "VivaNET command failed",
  },
  it: {
    power: "Alimentazione", turn_on: "Accendi", turn_off: "Spegni", volume_set: "Volume",
    volume_mute: "Silenzia", select_source: "Sorgente", media_previous_track: "Traccia precedente",
    media_next_track: "Traccia successiva", media_play: "Riproduci", media_pause: "Pausa",
    previous_station: "Stazione precedente", next_station: "Stazione successiva",
    preset: "Memoria",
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
        .header, label, .volume { display: flex; align-items: center; gap: 8px; }
        .header { justify-content: space-between; }
        h2, p { margin: 0; overflow-wrap: anywhere; }
        h2 { font-size: 1.15rem; }
        .state, .metadata { color: var(--secondary-text-color); }
        .controls, .presets { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
        button, select { font: inherit; color: inherit; background: var(--card-background-color);
          border: 1px solid var(--divider-color); border-radius: 8px; min-height: 36px; }
        button { min-width: 40px; padding: 0 8px; cursor: pointer; }
        input, select { min-width: 0; flex: 1; }
        input { accent-color: var(--primary-color); }
        button[aria-pressed="true"] { color: var(--primary-color); }
        .power[aria-pressed="true"] { border-color: currentColor; }
        .volume label { min-width: 0; flex: 1; }
        .mute { display: grid; place-items: center; }
        .mute[aria-pressed="true"] .sound-on,
        .mute:not([aria-pressed="true"]) .sound-off { display: none; }
        .error { color: var(--error-color); }
      </style>
      <ha-card>
        <div class="content">
          <div class="header"><h2></h2><button type="button" class="power">&#x23FB;</button></div>
          <p class="state"></p>
          <p class="metadata" hidden></p>
          <label class="source" hidden><span></span><select></select></label>
          <div class="controls" hidden>
            <button type="button" data-service="media_previous_track">&#x23EE;</button>
            <button type="button" data-service="media_play">&#x25B6;</button>
            <button type="button" data-service="media_pause">&#x23F8;</button>
            <button type="button" data-service="media_next_track">&#x23ED;</button>
          </div>
          <div class="presets" role="group" hidden>
            <span></span>
            ${RADIO_PRESETS.map((preset) => `<button type="button" data-preset="${preset}">${preset}</button>`).join("")}
          </div>
          <div class="volume" hidden>
            <label><span></span><input type="range" min="0" max="1" step="0.02"></label>
            <button type="button" class="mute" hidden>
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3 9h4l5-4v14l-5-4H3z"/>
                <path class="sound-on" d="M16 9a4 4 0 0 1 0 6m3-8a7 7 0 0 1 0 10"/>
                <path class="sound-off" d="m16 9 5 6m0-6-5 6"/>
              </svg>
            </button>
          </div>
          <p class="error" role="alert" hidden></p>
        </div>
      </ha-card>`;
    this._heading = root.querySelector("h2");
    this._state = root.querySelector(".state");
    this._metadata = root.querySelector(".metadata");
    this._power = root.querySelector(".power");
    this._controls = root.querySelector(".controls");
    this._buttons = this._controls.querySelectorAll("button");
    this._presets = root.querySelector(".presets");
    this._presetButtons = this._presets.querySelectorAll("button");
    this._source = root.querySelector("select");
    this._volumeRow = root.querySelector(".volume");
    this._volume = root.querySelector("input");
    this._mute = root.querySelector(".mute");
    this._error = root.querySelector(".error");
    this._power.onclick = () => this._call(this._power.dataset.service);
    for (const button of this._buttons) {
      button.onclick = () => this._call(button.dataset.service);
    }
    for (const button of this._presetButtons) {
      button.onclick = () => this._call("recall_radio_preset", { preset: Number(button.dataset.preset) }, "vivanet");
    }
    this._mute.onclick = () => this._call("volume_mute", {
      is_volume_muted: this._mute.getAttribute("aria-pressed") !== "true",
    });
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
    const available = Boolean(entity && !["unavailable", "unknown"].includes(entity.state));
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
    this._power.setAttribute("aria-label", labels.power);
    this._power.setAttribute("aria-pressed", String(active));

    const player = active && PLAYER_SOURCES.has(attrs.source);
    const radio = active && RADIO_SOURCES.has(attrs.source);
    for (const button of this._buttons) {
      const service = button.dataset.service;
      const skip = service === "media_previous_track" || service === "media_next_track";
      const label = radio && skip
        ? labels[service === "media_previous_track" ? "previous_station" : "next_station"]
        : labels[service];
      button.hidden = !supports(service) || !(player || (radio && skip));
      button.title = label;
      button.setAttribute("aria-label", label);
    }
    this._controls.hidden = !Array.from(this._buttons).some((button) => !button.hidden);
    this._presets.hidden = !radio;
    this._presets.firstElementChild.textContent = labels.preset;
    this._presets.setAttribute("aria-label", labels.preset);
    for (const button of this._presetButtons) {
      button.setAttribute("aria-label", `${labels.preset} ${button.dataset.preset}`);
    }

    const sources = attrs.source_list ?? [];
    this._source.parentElement.hidden = !active || !supports("select_source") || !sources.length;
    this._source.previousElementSibling.textContent = labels.select_source;
    if (JSON.stringify(this._sources) !== JSON.stringify(sources)) {
      this._source.replaceChildren(...sources.map((source) => new Option(source, source)));
      this._sources = sources;
    }
    this._source.value = attrs.source ?? "";
    const showVolume = active && supports("volume_set") && attrs.volume_level != null;
    const showMute = active && supports("volume_mute");
    this._volumeRow.hidden = !showVolume && !showMute;
    this._volume.parentElement.hidden = !showVolume;
    this._mute.hidden = !showMute;
    this._mute.title = labels.volume_mute;
    this._mute.setAttribute("aria-label", labels.volume_mute);
    this._mute.setAttribute("aria-pressed", String(Boolean(attrs.is_volume_muted)));
    this._volume.previousElementSibling.textContent = labels.volume_set;
    if (this.shadowRoot.activeElement !== this._volume) this._volume.value = attrs.volume_level ?? 0;
  }

  async _call(service, data = {}, domain = "media_player") {
    this._error.hidden = true;
    try {
      await this._hass.callService(domain, service, {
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
