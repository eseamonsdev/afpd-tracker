(() => {
"use strict";
const dateObject = date => new Date(`${date}T12:00:00Z`);
const dateFormat = new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "long", day: "numeric", year: "numeric" });
const timeFormat = new Intl.DateTimeFormat("en-US", { timeZone: "America/Denver", hour: "numeric", minute: "2-digit", second: "2-digit" });
const monthFormat = new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "long", year: "numeric" });
const durationText = seconds => { const whole = Math.floor(Number.isFinite(seconds) ? Math.max(0, seconds) : 0); return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`; };
  const radioIds = (call) => {
    const ids = [...new Set([
      ...(Array.isArray(call?.radio_ids) ? call.radio_ids : []),
      ...(Array.isArray(call?.srcList) ? call.srcList.map(source => source?.src) : [])
    ].filter(id => typeof id === "string" || typeof id === "number")
      .map(id => String(id).trim()).filter(id => /^[1-9]\d*$/.test(id)))];
    return ids;
  };

const isDispatchId = id => id.startsWith("904");
const unavailableAudio = call => call?.audio_status === "unavailable";
const placeholderAudio = "/records/openmhz/place-holder-audio.m4a";
const playbackSource = (call, fallback) => unavailableAudio(call) ? placeholderAudio : fallback;

function createIdentity(getDate) {
  let afpdIds = new Set(), agencyIds = {}, datedAgencyIds = {};
  const agencyId = id => datedAgencyIds[getDate()]?.[id] || agencyIds[id];
  let sharedRadioUse = {};
  let officerDays = {}, strongAssociations = {}, withheldDates = {}, associationExclusions = {}, clipOverrides = {}, informationNumber = 0, closeInformation = null, activeInformation = null;
  document.addEventListener?.("pointerdown", event => {
    if (activeInformation && !activeInformation.contains(event.target)) closeInformation?.();
  });
  const associationLabels = {
    confirmed: "Confirmed for this date",
    "confirmed-clip": "Confirmed for this clip",
    "confirmed-association": "Personally confirmed association",
    observed: "Association this day",
    strong: "Strong association",
    possible: "Possible association",
    "shared-use": "Shared Use",
    "single-day": "Single-day association"
  };
  const officerAssociation = (id, call) => {
    if (isDispatchId(id) || agencyId(id)) return [];
    const date = getDate();
    const asEntries = value => (Array.isArray(value) ? value : value ? [value] : [])
      .filter(entry => entry?.display_eligible !== false && typeof entry?.name === "string" && associationLabels[entry.status]);
    const override = asEntries(clipOverrides[call?.original_filename]?.[id]);
    if (override.length) return override;
    const shared = sharedRadioUse[date]?.[id];
    if (shared?.length) {
      return [{ name: [...new Set(shared.map(entry => entry.name))].join(" · "), status: "shared-use" }];
    }
    const dated = asEntries(officerDays[date]?.[id]);
    // A dated owner identification replaces every usual identity for this ID,
    // including another person's strong association. It applies only this day.
    const confirmed = dated.filter(entry => ["confirmed", "single-day"].includes(entry.status));
    if (confirmed.length) return confirmed;
    if (withheldDates[date]?.includes(id)) return [];
    const exclusion = associationExclusions[date]?.[id];
    if (exclusion) return asEntries(exclusion.associations);
    const general = asEntries(strongAssociations[id]);
    // Support older, reviewed dated strength entries without displaying raw
    // observed/transcript candidates as a competing identity.
    if (!general.length) general.push(...dated.filter(entry => ["strong", "possible"].includes(entry.status)));
    const tier = ["confirmed-association", "strong", "possible"].find(status => general.some(entry => entry.status === status));
    return general.filter(entry => entry.status === tier);
  };
  const associationNote = (entry, sharedEvidence) => {
    const date = dateFormat.format(dateObject(getDate()));
    if (entry.status === "shared-use") return `The listed officers used this radio on ${date}. The label leaves the speaker in this clip unspecified.`;
    if (entry.status === "confirmed-clip") {
      const note = entry.note ?? `This clip has an explicit identification of ${entry.name}.`;
      return sharedEvidence?.length ? `${note} The evidence below documents separate instances of the listed officers using this radio on ${date}.` : note;
    }
    const count = Number(entry.evidence_days) || 1;
    const dates = Array.isArray(entry.evidence_dates) ? entry.evidence_dates.join(", ") : "";
    const description = entry.status === "confirmed-association"
      ? `Eric has personally confirmed the association between this radio ID and ${entry.name}. This confirms the association, not the speaker in every recording or on ${date}.`
      : ["strong", "possible"].includes(entry.status)
      ? `Named exchanges associate this radio ID with ${entry.name} on ${count} ${count === 1 ? "date" : "dates"}. An association has not been confirmed for ${date}. The ${entry.status} association carries from evidence on other dates; it is not a confirmation of the selected date.`
      : `Named exchanges associate this radio ID with ${entry.name} on ${date}.` +
        (entry.status === "single-day" ? " This is the only supported date; the name is not extended to other dates." : "");
    const evidence = Array.isArray(entry.evidence) ? entry.evidence.map(row => `${row.evidence}${row.name_heard ? ` [Name heard: ${row.name_heard}]` : ""}${row.clips?.length ? ` (talkgroup ${row.talkgroup}, clips ${row.clips.join(", ")})` : ""}`).join(" ") : "";
    const review = entry.review_status === "pending" ? " This includes imported observations awaiting Eric’s review; original uncertainty and alternative names are retained." : "";
    return `${description}${review}${evidence ? ` Evidence: ${evidence}` : ""}${dates ? ` Evidence dates: ${dates}.` : ""} This does not independently verify the speaker in every clip.`;
  };
  const radioIdText = (call) => {
    const ids = radioIds(call);
    return ids.length ? `Radio ID${ids.length > 1 ? "s" : ""}: ${ids.map(id => {
      if (isDispatchId(id)) return `${id} · Dispatch`;
      if (agencyId(id)) return `${id} · ${agencyId(id)}`;
      const entries = officerAssociation(id, call);
      return entries.length ? `${id} · ${entries.map(entry => `${entry.name} · ${associationLabels[entry.status]}`).join("; ")}` : afpdIds.has(id) ? `${id} · AFPD` : id;
    }).join(", ")}` : "";
  };

  function informationControl(entry, id) {
    const wrapper = document.createElement("span");
    wrapper.className = "radio-association-info";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "radio-info-button";
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", "12"); circle.setAttribute("cy", "12"); circle.setAttribute("r", "9");
    const mark = document.createElementNS("http://www.w3.org/2000/svg", "path");
    mark.setAttribute("d", "M12 11v6M12 7h.01");
    svg.append(circle, mark);
    button.append(svg);
    const sharedEvidence = sharedRadioUse[getDate()]?.[id];
    button.setAttribute("aria-label", entry.status === "shared-use" ? `Shared-use information for radio ${id}` : `Association information for ${entry.name}`);
    button.setAttribute("aria-expanded", "false");
    const popup = document.createElement("span");
    popup.id = `radio-association-info-${++informationNumber}`;
    popup.className = "radio-association-popup";
    popup.setAttribute("role", "note");
    popup.hidden = true;
    button.setAttribute("aria-controls", popup.id);
    button.setAttribute("aria-describedby", popup.id);
    const note = document.createElement("span");
    note.textContent = associationNote(entry, sharedEvidence);
    popup.append(note);
    if (sharedEvidence?.length) {
      const talkgroups = { 5922: "Law 2", 6001: "Car-to-Car", 6036: "Talkgroup 6036" };
      for (const record of sharedEvidence) {
        const evidence = document.createElement("span");
        evidence.className = "radio-shared-evidence";
        const officer = document.createElement("strong");
        officer.textContent = record.name;
        const details = document.createElement("span");
        const clips = `${talkgroups[record.talkgroup]} ${record.clips.length === 1 ? "clip" : "clips"} ${record.clips.join(", ")}`;
        details.textContent = ` · ${clips}. ${record.evidence}`;
        const recording = document.createElement("a");
        recording.href = record.source_url;
        recording.textContent = "Listen on OpenMHz";
        recording.setAttribute("aria-label", `Listen to ${record.name} evidence on OpenMHz`);
        evidence.append(officer, details, recording);
        popup.append(evidence);
      }
    }
    const link = document.createElement("a");
    link.href = sharedEvidence?.length
      ? `/police-radio-resources/#shared-radio-${getDate()}-${id}`
      : `/police-radio-resources/#radio-id-${encodeURIComponent(id)}${entry.officer_id ? `-${encodeURIComponent(entry.officer_id)}` : ""}`;
    link.textContent = "View evidence";
    popup.append(link);
    let pinned = false, suppressFocus = false;
    const hide = () => {
      popup.hidden = true;
      pinned = false;
      button.setAttribute("aria-expanded", "false");
    };
    const show = () => {
      if (closeInformation !== hide) closeInformation?.();
      closeInformation = hide;
      activeInformation = wrapper;
      popup.hidden = false;
      button.setAttribute("aria-expanded", "true");
    };
    wrapper.addEventListener("mouseenter", show);
    wrapper.addEventListener("mouseleave", () => {
      if (!pinned && !wrapper.contains(document.activeElement)) hide();
    });
    button.addEventListener("focus", () => { if (!suppressFocus) show(); });
    wrapper.addEventListener("focusout", event => {
      if (!wrapper.contains(event.relatedTarget)) hide();
    });
    button.addEventListener("click", () => {
      if (pinned) hide();
      else { show(); pinned = true; }
    });
    wrapper.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        hide(); suppressFocus = true; button.focus(); suppressFocus = false;
      }
    });
    wrapper.append(button, popup);
    return wrapper;
  }

  function renderRadioIds(element, call, { showAssociationDetails = true } = {}) {
    element.replaceChildren();
    const ids = radioIds(call);
    if (!ids.length) return;
    const caption = document.createElement("span");
    caption.className = "radio-id-caption";
    caption.textContent = `Radio ID${ids.length > 1 ? "s" : ""}: `;
    element.append(caption);
    ids.forEach((id, index) => {
      const item = document.createElement("span");
      item.className = "radio-id-association";
      const number = document.createElement("strong");
      number.textContent = id;
      item.append(number);
      const entries = officerAssociation(id, call);
      const roleLabel = isDispatchId(id) ? "Dispatch" : agencyId(id) || (!entries.length && afpdIds.has(id) ? "AFPD" : "");
      if (roleLabel) {
        const role = document.createElement("span");
        role.className = "radio-role-label";
        role.textContent = ` · ${roleLabel}`;
        item.append(role);
      } else for (const entry of entries) {
        const officer = document.createElement("span");
        officer.className = "radio-officer-name";
        officer.textContent = ` · ${entry.name}`;
        item.append(officer);
        if (!showAssociationDetails) continue;
        const status = document.createElement("span");
        status.className = "radio-association-status";
        status.textContent = ` · ${associationLabels[entry.status]}`;
        item.append(status);
        if (["confirmed", "confirmed-clip"].includes(entry.status) &&
            /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(entry.officer_id ?? "")) {
          const photo = document.createElement("img");
          photo.className = "radio-officer-thumbnail";
          photo.alt = "";
          photo.width = 40;
          photo.height = 40;
          photo.loading = "lazy";
          photo.decoding = "async";
          photo.addEventListener("error", () => { photo.hidden = true; });
          photo.src = `/officer-photos/thumbnails/${entry.officer_id}-thumbnail.webp`;
          item.append(photo);
        }
        item.append(informationControl(entry, id));
      }
      element.append(item);
      if (index < ids.length - 1) {
        const separator = document.createElement("span");
        separator.textContent = ", ";
        element.append(separator);
      }
    });
  }


  async function load() {
    try {
      const response = await fetch("/records/openmhz/officer-associations.json");
      const data = response.ok ? await response.json() : null;
      if ([2, 3, 4].includes(data?.schema_version) && data.days && typeof data.days === "object") {
        officerDays = data.days;
        withheldDates = data.withheld_dates ?? {};
        sharedRadioUse = data.shared_radio_use ?? {};
        associationExclusions = data.association_exclusions ?? {};
        clipOverrides = data.clip_overrides ?? {};
        // Thresholds and conflict decisions are generated once at build time.
        strongAssociations = [3, 4].includes(data.schema_version) ? data.associations ?? {} : {};
      }
    } catch { /* Numeric IDs remain available when evidence cannot load. */ }
  }
  return { load, render: renderRadioIds, text: radioIdText, close: () => closeInformation?.(),
    setAfpdRadioIds(values, identifiers = {}, datedIdentifiers = {}) {
      const validIdentifiers = entries => Object.fromEntries(Object.entries(entries ?? {}).filter(([id, agency]) => /^[1-9]\d*$/.test(id) && typeof agency === "string" && /^\d+J\d+$/.test(agency)));
      datedAgencyIds = Object.fromEntries(Object.entries(datedIdentifiers).filter(([date]) => /^\d{4}-\d{2}-\d{2}$/.test(date)).map(([date, entries]) => [date, validIdentifiers(entries)]));
      agencyIds = Object.fromEntries(Object.entries(identifiers).filter(([id, agency]) => /^[1-9]\d*$/.test(id) && typeof agency === "string" && /^\d+J\d+$/.test(agency)));
      afpdIds = new Set((Array.isArray(values) ? values : [])
        .filter(id => ["string", "number"].includes(typeof id))
        .map(id => String(id).trim()).filter(id => /^[1-9]\d*$/.test(id)));
    }
  };
}

function transcriptUI(get, initiallyOpen = false) {
  const toggle = get("transcript-toggle"), panel = get("transcript");
  const status = get("transcript-status"), text = get("transcript-text");
  const note = get("call-note"), noteText = get("call-note-text");
  let on = initiallyOpen, call, available = false;
  if (toggle && on) { toggle.setAttribute("aria-pressed", "true"); toggle.textContent = "Transcript: On"; }
  function render() {
    if (!panel || !status || !text) return;
    if (toggle) { toggle.hidden = !available; toggle.disabled = !available; }
    panel.hidden = !available || !on;
    const content = typeof call?.transcript === "string" ? call.transcript.trim() : "";
    text.textContent = panel.hidden ? "" : !call ? "Choose a clip to see its transcript." : content || "[no transcript available]";
    status.hidden = panel.hidden || !call || !content;
    status.textContent = status.hidden ? "" : call.validated === true ? "✓ Verified" : "AI-generated · Unverified";
    status.setAttribute("data-verified", String(call?.validated === true));
    if (note && noteText) {
      const content = typeof call?.note === "string" ? call.note.trim() : "";
      note.hidden = panel.hidden || !content;
      noteText.textContent = note.hidden ? "" : content;
    }
    panel.scrollTop = 0;
  }
  toggle?.addEventListener("click", () => {
    if (!available) return;
    on = !on;
    toggle.setAttribute("aria-pressed", String(on));
    toggle.textContent = `Transcript: ${on ? "On" : "Off"}`;
    render();
  });
  return { update(next, enabled) { call = next; available = enabled && !unavailableAudio(call); render(); } };
}
function bindRow(row, button, choose) {
  button.disabled = false;
  button.addEventListener("click", choose);
  row?.addEventListener("click", event => {
    if (event.target.closest("button, a, .radio-association-info")) return;
    choose();
  });
}
function clipRow(call, index, identity, choose) {
  const row = document.getElementById("radio-clip-row-template").content.firstElementChild.cloneNode(true);
  const button = row.querySelector(".radio-clip");
  const time = row.querySelector("[data-radio-time]");
  time.dateTime = new Date(call.epoch * 1000).toISOString();
  time.textContent = timeFormat.format(new Date(call.epoch * 1000));
  row.querySelector("[data-radio-number]").textContent = ` · ${index + 1}`;
  row.querySelector("[data-radio-duration]").textContent = `${call.displayed_seconds} sec`;
  const ids = identity.text(call);
  button.setAttribute("aria-label", `Play clip ${index + 1}, ${time.textContent}, ${call.displayed_seconds} seconds${ids ? `, ${ids}` : ""}`);
  const line = row.querySelector(".radio-ids");
  line.hidden = !ids;
  identity.render(line, call);
  if (unavailableAudio(call)) {
    const notice = document.createElement("span");
    notice.className = "radio-audio-unavailable";
    notice.textContent = "Original audio unavailable";
    row.append(notice);
    button.setAttribute("aria-label", button.getAttribute("aria-label") + ", Original audio unavailable, one-second silent placeholder");
  }
  bindRow(row, button, choose);
  return { row, button };
}

function playbackEngine({ get, getCalls, getButtons, clipSource, label, singlePlayer = true, onSelect, onReset = () => {}, endMessage = "" }) {
  let audio = get("audio"), nextAudio = singlePlayer ? null : document.createElement("audio");
  audio.preload = "auto";
  if (nextAudio) { nextAudio.preload = "auto"; nextAudio.hidden = true; audio.after(nextAudio); }
  const players = nextAudio ? [audio, nextAudio] : [audio];
  const play = get("play"), seek = get("seek"), autoplay = get("autoplay"), showCurrent = get("show-current");
  function setPlayState(playing) {
    const label = playing ? "Pause selected clip" : "Play selected clip";
    play.setAttribute("data-playing", String(playing));
    play.setAttribute("aria-label", label);
    play.setAttribute("title", label);
  }
  setPlayState(false);
  const current = get("current"), message = get("player-message");
  const controlsToggle = get("controls-toggle"), extraControls = get("extra-controls");
  if (controlsToggle && extraControls) {
    controlsToggle.hidden = false;
    controlsToggle.addEventListener("click", () => {
      const expanded = controlsToggle.getAttribute("aria-expanded") !== "true";
      extraControls.hidden = !expanded;
      controlsToggle.setAttribute("aria-expanded", String(expanded));
      if (!controlsToggle.hasAttribute("data-icon-only")) controlsToggle.textContent = expanded ? "Hide Controls" : "Show Controls";
    });
  }

  let selected = -1, auto = false, playbackRequest = 0;
  let following = false, followedPosition = null;
  function setFollowing(enabled) {
    following = enabled;
    showCurrent?.setAttribute("aria-pressed", String(enabled));
  }
  function followClip() {
    if (!following) return;
    const clip = getButtons()[selected];
    if (!clip) return;
    const panel = showCurrent.closest(".radio-player");
    const clearance = Math.max(0, panel.getBoundingClientRect().bottom) + 16;
    const bounds = clip.getBoundingClientRect();
    if (bounds.top >= clearance && bounds.bottom <= window.innerHeight - 16) return;
    clip.style.scrollMarginTop = `${panel.offsetHeight + 32}px`;
    clip.style.scrollMarginBottom = "16px";
    // Instant positioning cannot keep animating after the listener starts browsing.
    clip.scrollIntoView({ behavior: "instant", block: "nearest", inline: "nearest" });
    followedPosition = [window.scrollX, window.scrollY];
  }
  const stopFollowing = () => setFollowing(false);
  window.addEventListener?.("wheel", stopFollowing, { passive: true });
  window.addEventListener?.("touchmove", stopFollowing, { passive: true });
  window.addEventListener?.("keydown", event => {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target?.closest?.("input, textarea, select, button, a, [contenteditable]")) return;
    if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) stopFollowing();
  });
  window.addEventListener?.("scroll", () => {
    // Ignore our own positioning; scrollbar drags and other page scrolling opt out.
    if (following && (!followedPosition || window.scrollX !== followedPosition[0] || window.scrollY !== followedPosition[1])) stopFollowing();
  }, { passive: true });
  let lastPlayingAudio = null, keepPlaybackPlayer = false;
  let prefetchedClip = null, prefetchController = null, activeObjectUrl = null;
  function clearAudio(player) {
    if (!player) return;
    player.pause();
    if (player.hasAttribute("src")) {
      player.removeAttribute("src");
      player.load();
    }
  }

  function clearPrefetchedClip() {
    prefetchController?.abort();
    prefetchController = null;
    if (prefetchedClip?.url) URL.revokeObjectURL(prefetchedClip.url);
    prefetchedClip = null;
  }

  function clearActiveObjectUrl() {
    if (activeObjectUrl) URL.revokeObjectURL(activeObjectUrl);
    activeObjectUrl = null;
  }

  async function prefetchNextClip() {
    if (!auto || selected < 0 || !getCalls()[selected + 1]) {
      clearPrefetchedClip();
      return;
    }
    const index = selected + 1;
    const source = clipSource(index);
    if (prefetchedClip?.source === source) return;
    clearPrefetchedClip();
    const prefetch = new AbortController();
    const entry = { index, source, url: null };
    prefetchController = prefetch;
    prefetchedClip = entry;
    try {
      const response = await fetch(source, { signal: prefetch.signal });
      if (!response.ok) throw new Error("Unable to preload clip");
      const blob = await response.blob();
      if (prefetch.signal.aborted || prefetchedClip !== entry || !auto || selected + 1 !== index || clipSource(index) !== source) return;
      entry.url = URL.createObjectURL(blob);
      prefetchController = null;
    } catch (error) {
      if (prefetchedClip === entry) prefetchedClip = null;
      if (prefetchController === prefetch) prefetchController = null;
    }
  }

  function prepareNextClip() {
    if (singlePlayer) {
      prefetchNextClip();
      return;
    }
    if (!auto || selected < 0 || !getCalls()[selected + 1]) {
      clearAudio(nextAudio);
      return;
    }
    const source = clipSource(selected + 1);
    if (nextAudio.getAttribute("src") === source) return;
    clearAudio(nextAudio);
    nextAudio.src = source;
    nextAudio.load();
  }

  function updateDuration() {
    if (selected < 0 || !Number.isFinite(audio.duration)) return;
    seek.max = audio.duration;
    seek.disabled = false;
    get("duration").textContent = durationText(audio.duration);
  }

  function resetPlayer() {
    setFollowing(false);
    followedPosition = null;
    clearPrefetchedClip();
    clearActiveObjectUrl();
    selected = -1;
    playbackRequest++;
    players.forEach(clearAudio);
    play.disabled = true;
    if (showCurrent) showCurrent.disabled = true;
    seek.disabled = true;
    seek.value = 0;
    seek.max = 0;
    setPlayState(false);
    get("elapsed").textContent = "0:00";
    get("duration").textContent = "0:00";
    current.textContent = "Choose a clip to listen";
    onReset();
    message.textContent = "";
  }

  async function startPlayback() {
    const player = audio, source = player.getAttribute("src"), token = playbackRequest;
    try {
      await player.play();
    } catch (error) {
      if (token !== playbackRequest || player !== audio || source !== player.getAttribute("src") || error.name === "AbortError") return;
      // Safari grants playback permission per media element. If it rejects a
      // preloaded handoff, continue on the element that already played audio.
      if (error.name === "NotAllowedError" && lastPlayingAudio && player !== lastPlayingAudio) {
        keepPlaybackPlayer = true;
        const fallback = lastPlayingAudio;
        nextAudio = player;
        audio = fallback;
        playbackRequest++;
        clearAudio(nextAudio);
        audio.src = source;
        audio.load();
        updateDuration();
        startPlayback();
        return;
      }
      message.textContent = "Playback could not start. Press Play to try again or choose another clip.";
    }
  }

  function chooseClip(index) {
    if (!getCalls()[index]) return;
    if (getButtons()[selected]) getButtons()[selected].removeAttribute("aria-current");
    playbackRequest++;
    audio.pause();
    const source = clipSource(index);
    const prefetched = singlePlayer && prefetchedClip?.source === source && prefetchedClip.url ? prefetchedClip : null;
    const prepared = Boolean(prefetched) || (!singlePlayer && !keepPlaybackPlayer && nextAudio.getAttribute("src") === source && !nextAudio.error);
    if (prepared && !singlePlayer) [audio, nextAudio] = [nextAudio, audio];
    clearAudio(nextAudio);
    if (prefetched) {
      prefetchedClip = null;
      prefetchController = null;
    } else {
      clearPrefetchedClip();
    }
    clearActiveObjectUrl();
    selected = index;
    const call = getCalls()[index];
    getButtons()[index].setAttribute("aria-current", "true");
    current.textContent = label(index) + (unavailableAudio(call) ? " · Original audio unavailable" : "");
    onSelect(call, index);
    message.textContent = "";
    seek.disabled = true;
    seek.max = 0;
    seek.value = 0;
    get("elapsed").textContent = "0:00";
    get("duration").textContent = durationText(call.displayed_seconds);
    play.disabled = false;
    if (showCurrent) showCurrent.disabled = false;
    if (prefetched) {
      audio.src = prefetched.url;
      activeObjectUrl = prefetched.url;
      audio.load();
    } else if (!prepared) {
      audio.src = source;
      audio.load();
    }
    // A preloaded player may have fired loadedmetadata while it was inactive.
    updateDuration();
    startPlayback();
    followClip();
  }

  showCurrent?.addEventListener("click", () => {
    if (!getButtons()[selected]) return;
    setFollowing(!following);
    followedPosition = [window.scrollX, window.scrollY];
    followClip();
  });
  autoplay.addEventListener("click", () => {
    auto = !auto;
    autoplay.setAttribute("aria-pressed", String(auto));
    autoplay.textContent = `Autoplay: ${auto ? "On" : "Off"}`;
    if (!auto || !audio.paused) prepareNextClip();
  });
  play.addEventListener("click", () => {
    if (selected < 0) return;
    message.textContent = "";
    if (audio.paused) {
      if (audio.error) { audio.src = clipSource(selected); clearActiveObjectUrl(); audio.load(); }
      startPlayback();
    } else {
      audio.pause();
    }
  });
  seek.addEventListener("input", () => {
    if (Number.isFinite(audio.duration)) audio.currentTime = Math.min(audio.duration, Math.max(0, Number(seek.value)));
  });
  for (const player of players) {
    const onActive = (event, handler) => player.addEventListener(event, () => {
      if (player === audio) handler();
    });
    onActive("loadedmetadata", updateDuration);
    // Start preloading after current playback begins so it gets network priority.
    onActive("playing", () => {
      lastPlayingAudio = player;
      prepareNextClip();
    });
    onActive("timeupdate", () => {
      seek.value = audio.currentTime;
      get("elapsed").textContent = durationText(audio.currentTime);
      seek.setAttribute("aria-valuetext", `${durationText(audio.currentTime)} of ${durationText(audio.duration)}`);
    });
    onActive("play", () => {
      if (audio.paused) return;
      setPlayState(true);
    });
    onActive("pause", () => {
      if (!audio.paused) return;
      setPlayState(false);
    });
    onActive("ended", () => {
      if (!audio.ended) return;
      setPlayState(false);
      if (auto && selected >= 0 && selected + 1 < getCalls().length) {
        chooseClip(selected + 1);
      } else if (selected === getCalls().length - 1 && endMessage) message.textContent = endMessage;
    });
    onActive("error", () => {
      if (selected >= 0 && audio.error) message.textContent = "This clip could not be loaded. Choose another clip or press Play to retry.";
    });
  }


  window.addEventListener?.("pagehide", () => { playbackRequest++; audio.pause(); clearPrefetchedClip(); });
  return { choose: chooseClip, reset: resetPlayer, get selected() { return selected; } };
}
function archive(config) {
  config = { ...config };
  const root = document.getElementById(config.rootId); if (!root) return;
  const get = name => document.getElementById(`${config.prefix}-${name}`);
  const talkgroup = get("talkgroup");
  const params = new URL(window.location.href).searchParams;
  const clipsOnly = !!talkgroup && !config.adminTranscripts && params.has("clips");
  const clipTokens = clipsOnly ? params.get("clips").split(",").map(value => value.trim()) : [];
  const validClips = clipTokens.length > 0 && clipTokens.every(value => /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)));
  const requestedClips = new Set(validClips ? clipTokens.map(Number) : []);
  let archiveNumbers = [], transcriptUrl;
  const groups = {
    "6001": { name: "AFPD Car to Car", index: "index.json", transcript: "afpd-car-to-car", description: "Audio from a car-to-car radio talkgroup used by the American Fork Police Department (AFPD)." },
    "6036": { name: "AFPD Car to Car 2", index: "6036-index.json", transcript: "afpd-6036", description: "Audio from a second car-to-car radio talkgroup used by the American Fork Police Department (AFPD)." },
    "5922": { name: "Law 2 Northeast", index: "law-2-index.json", transcript: "law-2", description: "Recordings from Law 2 Northeast (talkgroup 5922), a dispatch channel that includes American Fork police traffic." }
  };
  let selectedTalkgroup = config.law2 ? "5922" : "6001";
  if (talkgroup) {
    const requested = params.get("talkgroup");
    selectedTalkgroup = Object.hasOwn(groups, requested) ? requested : "6001";
    config.law2 = selectedTalkgroup === "5922";
    talkgroup.value = selectedTalkgroup;
  }
  if (clipsOnly) {
    for (const element of document.querySelectorAll?.("[data-radio-full-day]") ?? []) element.hidden = true;
    if (get("heading")) get("heading").textContent = `${groups[selectedTalkgroup].name} (${selectedTalkgroup})`;
    const fullDay = get("full-day");
    if (fullDay) {
      const url = new URL(window.location.href);
      url.searchParams.delete("clips");
      fullDay.href = url.href;
      fullDay.hidden = false;
    }
  }
  const month = get("month"), day = get("day"), reviewProgress = get("review-progress"), progressDate = get("progress-date"), transcriptionCount = get("transcription-count"), verificationCount = get("verification-count");
  const calendar = get("calendar");
  let calendarDate = "";
  const selectedDate = () => calendar ? calendarDate : day.value;

  const list = get("clips"), section = get("clips-section"), status = get("status");
  const playerPanel = get("player-panel");
  if (playerPanel) playerPanel.hidden = true;
  section.hidden = true;
  const currentRadioIds = get("current-radio-ids"), transcriptDownload = get("transcript-download"), transcriptAvailability = get("transcript-availability");
  const base = "/records/openmhz/";
  let days = [], calls = [], buttons = [], folder = "", request = 0, controller, transcriptAvailable = false;
  let indexRequest = 0;
  const identity = createIdentity(selectedDate);
  const transcript = transcriptUI(get, !!config.adminTranscripts);
  function updateRadioIds(call) { if (currentRadioIds) { identity.render(currentRadioIds, call); currentRadioIds.hidden = !radioIds(call).length; } }
  const player = playbackEngine({
    get, getCalls: () => calls, getButtons: () => buttons,
    singlePlayer: !!talkgroup || config.law2 || /(^|-)afpd-tracker\.ericseamonsdeveloper\.workers\.dev$/.test(window.location.hostname) || /(^|\.)afpd-accountability\.com$/.test(window.location.hostname),
    clipSource: index => playbackSource(calls[index], `${base}${encodeURIComponent(folder)}/${encodeURIComponent(calls[index].original_filename)}`),
    label: index => `${dateFormat.format(dateObject(selectedDate()))} · ${timeFormat.format(new Date(calls[index].epoch * 1000))} · Clip ${archiveNumbers[index]}`,
    onSelect(call, index) { identity.close(); updateRadioIds(call); updateTranscript(); config.onClipSelected?.(call, index); },
    onReset() { updateRadioIds(); updateTranscript(); config.onClipSelected?.(null); }
  });
  function updateTranscript() { transcript.update(calls[player.selected], transcriptAvailable); }
  function resetPlayer() {
    if (transcriptUrl) { URL.revokeObjectURL(transcriptUrl); transcriptUrl = null; }
    if (playerPanel) playerPanel.hidden = true;
    transcriptAvailable = false;
    if (reviewProgress) reviewProgress.hidden = true;
    if (progressDate) progressDate.textContent = "";
    if (transcriptionCount) transcriptionCount.textContent = "";
    if (verificationCount) verificationCount.textContent = "";
    if (transcriptDownload) { transcriptDownload.hidden = true; transcriptDownload.removeAttribute("href"); transcriptDownload.removeAttribute("download"); }
    if (transcriptAvailability) transcriptAvailability.hidden = true;
    player.reset();
  }
  async function loadDay() {
    const token = ++request;
    controller?.abort();
    controller = new AbortController();
    identity.close();
    resetPlayer();
    calls = []; buttons = []; list.replaceChildren();
    section.hidden = true;
    section.setAttribute("aria-busy", "true");
    status.textContent = "Loading clips…";
    const entry = days.find((entry) => entry.date === selectedDate());
    if (config.law2 && get("coverage")) get("coverage").hidden = true;
    const url = new URL(window.location.href);
    url.searchParams.set("date", selectedDate());
    if (talkgroup) url.searchParams.set("talkgroup", selectedTalkgroup);
    if (url.href !== window.location.href) {
      window.history.replaceState(window.history.state, "", url.href);
    }
    if (!entry || (config.law2 && entry.enableDay !== true)) {
      const groupName = groups[selectedTalkgroup].name;
      const selected = dateObject(selectedDate());
      const description = Number.isFinite(selected.getTime()) ? dateFormat.format(selected) : "the selected date";
      status.textContent = `No ${groupName} recordings are available for ${description}. Choose another date.`;
      section.setAttribute("aria-busy", "false");
      return;
    }
    folder = entry.folder;
    try {
      const response = await fetch(`${base}${encodeURIComponent(folder)}/calls.json`, { signal: controller.signal, cache: "no-cache" });
      if (!response.ok) throw new Error("Unable to load clips");
      const data = await response.json();
      if (token !== request) return;
      if (!Array.isArray(data.calls) || data.date !== entry.date) throw new Error("Invalid manifest");
      calls = data.calls.map((call) => {
        if (!Number.isFinite(call.epoch) || !/^[\w.-]+\.m4a$/.test(call.original_filename)) {
          throw new Error("Invalid clip");
        }
        return call;
      }).sort((a, b) => a.epoch - b.epoch);
      archiveNumbers = calls.map((_, index) => index + 1);
      if (clipsOnly) {
        archiveNumbers = archiveNumbers.filter(number => requestedClips.has(number));
        calls = calls.filter((_, index) => requestedClips.has(index + 1));
      }
      if (config.enrichCalls) await config.enrichCalls(calls, entry, controller.signal);
      if (token !== request) return;
      const hasAudio = calls.some(call => !unavailableAudio(call));
      if (playerPanel) playerPanel.hidden = !hasAudio;
      section.hidden = !hasAudio;
      // The enabled-date index owns any explicit setting; older indexes fall
      // back to the manifest. Both archives use the same transcript controls.
      const transcriptEnabled = typeof entry.enableTranscription === "boolean"
        ? entry.enableTranscription : data.enableTranscription;
      transcriptAvailable = hasAudio && (config.adminTranscripts || (transcriptEnabled === true && (!config.law2 || calls.some(call => typeof call.transcript === "string" && call.transcript.trim()))));
      if (config.law2 && get("coverage")) { get("coverage").textContent = entry.coverageNote || ""; get("coverage").hidden = clipsOnly || !entry.coverageNote; }
      if (transcriptDownload && transcriptAvailable && !config.adminTranscripts) {
        const filename = `${groups[selectedTalkgroup].transcript}-transcript-${entry.date}${clipsOnly ? "-selected-clips" : ""}.txt`;
        let href = `${base}${encodeURIComponent(folder)}/${filename}`;
        if (clipsOnly) {
          const text = calls.map((call, index) => {
            const transcript = typeof call.transcript === "string" ? call.transcript.trim() : "";
            const note = typeof call.note === "string" ? call.note.trim() : "";
            return `Clip ${archiveNumbers[index]} · ${dateFormat.format(dateObject(entry.date))} · ${timeFormat.format(new Date(call.epoch * 1000))}\n${identity.text(call)}\nVerified: ${call.validated === true ? "Yes" : "No"}\n\n${unavailableAudio(call) ? "[original audio unavailable]" : transcript || "[no transcript available]"}${note ? `\n\nNote: ${note}` : ""}`;
          }).join("\n\n\n") + "\n";
          transcriptUrl = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
          href = transcriptUrl;
        }
        transcriptDownload.setAttribute("href", href);
        transcriptDownload.setAttribute("download", filename);
        transcriptDownload.hidden = false;
      }
      if (transcriptAvailability) transcriptAvailability.hidden = transcriptAvailable;
      updateTranscript();
      const fragment = document.createDocumentFragment();
      buttons = calls.map((call, index) => {
        const { row, button } = clipRow(call, archiveNumbers[index] - 1, identity, () => player.choose(index));
        fragment.append(row); return button;
      });
      list.append(fragment);
      config.onDayRendered?.(calls, list, entry, updateTranscript);
      if (reviewProgress && transcriptionCount && verificationCount) {
        const eligible = calls.filter(call => !unavailableAudio(call));
        const transcribed = eligible.filter(call => typeof call.transcript === "string" && call.transcript.trim()).length;
        const verified = eligible.filter(call => call.validated === true).length;
        transcriptionCount.textContent = `${transcribed} / ${eligible.length}`;
        verificationCount.textContent = `${verified} / ${eligible.length}`;
        if (progressDate) {
          const [year, month, day] = entry.date.split("-");
          progressDate.textContent = `for ${month}/${day}/${year}`;
        }
        reviewProgress.hidden = clipsOnly;
      }
      status.textContent = !hasAudio && calls.length ? "No audio recordings are available for this day." : calls.length ? `${dateFormat.format(dateObject(entry.date))} · ${calls.length} clips` : "No clips available for this day.";
      if (clipsOnly) {
        const missing = [...requestedClips].filter(number => !archiveNumbers.includes(number));
        status.textContent = `${dateFormat.format(dateObject(entry.date))} · ${calls.length} selected clip${calls.length === 1 ? "" : "s"}` +
          (missing.length ? `. Requested clips not available: ${missing.join(", ")}.` : "") +
          (!hasAudio && calls.length ? ". No audio recordings are available for these clips." : "");
      }
    } catch (error) {
      if (token !== request || error.name === "AbortError") return;
      calls = []; buttons = []; list.replaceChildren();
      if (playerPanel) playerPanel.hidden = true;
      section.hidden = true;
      status.textContent = config.adminTranscripts ? `Unable to load this day from the database: ${error.message}. Run make db-upload if this archive is new.` : "Unable to load this day. Select another day or reload the page to try again.";
    } finally {
      if (token === request) section.setAttribute("aria-busy", "false");
    }
  }

  function populateDays(selectedDate = "") {
    day.replaceChildren();
    for (const entry of days.filter((entry) => entry.date.startsWith(month.value))) {
      day.add(new Option(`${dateFormat.format(dateObject(entry.date))} — ${entry.count} clips`, entry.date));
    }
    if (selectedDate) day.value = selectedDate;
    day.disabled = !day.options.length;
    loadDay();
  }
  month?.addEventListener("change", () => populateDays());
  day?.addEventListener("change", loadDay);
  async function initialize(preferredDate = "") {
    const indexToken = ++indexRequest;
    const law2 = config.law2;
    if (talkgroup) {
      get("talkgroup-description").textContent = groups[selectedTalkgroup].description;
      get("talkgroup-note").hidden = !law2;
    }
    if (clipsOnly) {
      const date = params.get("date");
      if (!validClips || !/^\d{4}-\d{2}-\d{2}$/.test(date || "") ||
          !Number.isFinite(dateObject(date).getTime()) || dateObject(date).toISOString().slice(0, 10) !== date ||
          (params.has("talkgroup") && !Object.hasOwn(groups, params.get("talkgroup")))) {
        status.textContent = "This clip link is invalid. Use a valid date, talkgroup (6001, 6036 or 5922), and comma-separated clip numbers.";
        section.setAttribute("aria-busy", "false");
        return;
      }
    }
    try {
      const [response] = await Promise.all([fetch(`${base}${groups[selectedTalkgroup].index}`, { cache: "no-cache" }), identity.load()]);
      if (indexToken !== indexRequest) return;
      if (!response.ok) throw new Error("Unable to load dates");
      const index = await response.json();
      if (indexToken !== indexRequest) return;
      if (!Array.isArray(index.days)) throw new Error("Invalid index");
      if (config.law2) identity.setAfpdRadioIds(index.afpdRadioIds, index.agencyRadioIds, Object.fromEntries(index.days.filter(entry => entry.agencyRadioIds).map(entry => [entry.date, entry.agencyRadioIds])));
      else identity.setAfpdRadioIds([]);
      days = index.days.filter((entry) => (!config.law2 || (entry.enableDay === true && /^openmhz-afpd-law-2-\d{4}-\d{2}-\d{2}$/.test(entry.folder))) && /^\d{4}-\d{2}-\d{2}$/.test(entry.date) && /^[\w.-]+$/.test(entry.folder))
        .sort((a, b) => b.date.localeCompare(a.date));
      const requestedDate = preferredDate || new URL(window.location.href).searchParams.get("date");
      const keepRequested = talkgroup && /^\d{4}-\d{2}-\d{2}$/.test(requestedDate || "") &&
        Number.isFinite(dateObject(requestedDate).getTime()) && dateObject(requestedDate).toISOString().slice(0, 10) === requestedDate;
      month?.replaceChildren(); day?.replaceChildren();
      if (!days.length) {
        if (calendar) calendar.textContent = keepRequested ? `${dateFormat.format(dateObject(requestedDate))} — no recordings are available for this talkgroup.` : "No recordings are available yet.";
        if (keepRequested) calendarDate = requestedDate;
        if (playerPanel) playerPanel.hidden = true;
        section.hidden = true;
        month?.add(new Option("No months available", ""));
        day?.add(new Option("No days available", ""));
        status.textContent = "No recordings are available yet.";
        section.setAttribute("aria-busy", "false");
        return;
      }
      const initialDay = days.find((entry) => entry.date === requestedDate) ?? days[0];
      if (calendar) {
        calendarDate = keepRequested ? requestedDate : initialDay.date;
        if (clipsOnly) { loadDay(); return; }
        const picker = window.RadioDatePicker.create(calendar, {
          days, value: calendarDate, allowUnavailable: !!talkgroup,
          onChange(date) { calendarDate = date; loadDay(); }
        });
        if (!picker) throw new Error("No valid recording dates");
        loadDay();
      } else {
        for (const value of new Set(days.map((entry) => entry.date.slice(0, 7)))) {
          month.add(new Option(monthFormat.format(dateObject(`${value}-01`)), value));
        }
        month.value = initialDay.date.slice(0, 7);
        month.disabled = false;
        populateDays(initialDay.date);
      }
    } catch (error) {
      if (indexToken !== indexRequest) return;
      if (calendar) calendar.textContent = "Unable to load available dates. Reload the page to try again.";
      month?.replaceChildren(new Option("Unavailable", ""));
      day?.replaceChildren(new Option("Unavailable", ""));
      status.textContent = "Unable to load available dates. Reload the page to try again.";
      section.setAttribute("aria-busy", "false");
    }
  }
  talkgroup?.addEventListener("change", () => {
    const previousDate = selectedDate();
    selectedTalkgroup = talkgroup.value;
    config.law2 = selectedTalkgroup === "5922";
    ++request; controller?.abort(); identity.close(); resetPlayer();
    days = []; calls = []; buttons = []; list.replaceChildren();
    section.hidden = true;
    identity.setAfpdRadioIds([]);
    if (get("coverage")) get("coverage").hidden = true;
    if (calendar) calendar.textContent = "Loading available dates…";
    status.textContent = "Loading available dates…";
    section.setAttribute("aria-busy", "true");
    const url = new URL(window.location.href);
    url.searchParams.set("talkgroup", selectedTalkgroup);
    if (previousDate) url.searchParams.set("date", previousDate);
    window.history.replaceState(window.history.state, "", url.href);
    initialize(previousDate);
  });
  initialize();
}

function excerpt() {
  const root = document.getElementById("radio-excerpt"); if (!root) return;
  const aliases = { "transcript-toggle": "transcription-toggle", transcript: "transcription" };
  const get = name => root.querySelector(`#excerpt-${aliases[name] || name}`);
  const buttons = Array.from(root.querySelectorAll("[data-excerpt-clip]"));
  const calls = buttons.map(button => ({
    get source() { return button.dataset.source; },
    get original_filename() { return button.dataset.originalFilename; },
    get audio_status() { return button.dataset.audioStatus; },
    get displayed_seconds() { return Number(button.dataset.seconds); },
    get transcript() { return button.dataset.transcript || ""; },
    get note() { return button.dataset.note || ""; },
    get validated() { return button.dataset.validated === "true"; },
    get radio_ids() { return (button.dataset.radioIds || "").match(/[1-9]\d*/g) || []; }
  }));
  let associationDate = "";
  const identity = createIdentity(() => associationDate), transcript = transcriptUI(get);
  const dateFor = index => buttons[index]?.dataset.archiveDate || buttons[index]?.dataset.source?.match(/car-to-car-(\d{4}-\d{2}-\d{2})\//)?.[1] || "";
  const updateIdentity = index => {
    const line = get("current-radio-ids"); if (!line) return;
    associationDate = dateFor(index); identity.render(line, calls[index]); line.hidden = !radioIds(calls[index]).length;
  };
  const player = playbackEngine({ get, getCalls: () => calls, getButtons: () => buttons,
    clipSource: index => playbackSource(calls[index], calls[index].source), label: index => buttons[index].dataset.label,
    endMessage: "End of excerpt.",
    onSelect(call, index) { identity.close(); updateIdentity(index); transcript.update(call, Boolean(get("transcript-toggle"))); }
  });
  transcript.update(undefined, Boolean(get("transcript-toggle")));
  buttons.forEach((button, index) => {
    const row = button.closest?.("li");
    row?.classList.add("radio-clip-row");

    bindRow(row, button, () => player.choose(index));
  });
  identity.load().then(() => {
    buttons.forEach((button, index) => {
      const row = button.closest?.("li");
      const line = row?.querySelector(".radio-ids");
      associationDate = dateFor(index);
      if (line) identity.render(line, calls[index]);
      const label = button.getAttribute("aria-label") || "";
      button.setAttribute("aria-label", label.replace(/, Radio IDs?:.*$/, "") + (identity.text(calls[index]) ? `, ${identity.text(calls[index])}` : ""));
    });
    if (player.selected >= 0) updateIdentity(player.selected);
  });
  const download = get("transcript-download"); let downloadUrl;
  if (download) {
    download.hidden = false; download.setAttribute("href", "#");
    download.setAttribute("download", "afpd-car-to-car-transcript-" + window.location.pathname.split("/").filter(Boolean).at(-1) + ".txt");
    download.addEventListener("click", () => {
      if (downloadUrl) URL.revokeObjectURL(downloadUrl);
      const text = buttons.map((button, index) => {
        const call = calls[index];
        const ids = radioIds(call);
        const heading = [
          button.dataset.label,
          ids.length ? `Radio IDs: ${ids.join(", ")}` : "",
          `Verified: ${call.validated === true ? "Yes" : "No"}`
        ].filter(Boolean).join("\n");
        const content = call.transcript.trim() || "[no transcript available]";
        const note = call.note.trim();
        return heading + "\n\n" + content + (note ? `\n\nNote: ${note}` : "");
      }).join("\n\n\n") + "\n";
      downloadUrl = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" })); download.setAttribute("href", downloadUrl);
    });
  }
}
// Explicit admin evidence mode: its saved membership comes from D1, never from
// the public archive's clips query parameter or its enabled-day index.
function evidence(config) {
  const get = name => document.getElementById(`evidence-${name}`);
  let calls=[],buttons=[];
  const list=get('clips'), identity=createIdentity(()=>config.date);
  const transcript=transcriptUI(get,true);
  function updateTranscript(){transcript.update(calls[player.selected],true);}
  const player=playbackEngine({get,getCalls:()=>calls,getButtons:()=>buttons,
    singlePlayer:true,clipSource:index=>playbackSource(calls[index],calls[index].source),
    label:index=>`${dateFormat.format(dateObject(config.date))} · ${timeFormat.format(new Date(calls[index].epoch*1000))} · Clip ${calls[index].clip_number}`,
    endMessage:'End of evidence group.',
    onSelect(call,index){
      identity.close();const line=get('current-radio-ids');identity.render(line,call,{showAssociationDetails:false});line.hidden=!radioIds(call).length;
      updateTranscript();config.onClipSelected?.(call,index);
    },
    onReset(){updateTranscript();config.onClipSelected?.(null);}
  });
  function render(next){
    player.reset();identity.close();calls=next;buttons=[];list.replaceChildren();
    get('player-panel').hidden=calls.length===0;
    const fragment=document.createDocumentFragment();
    calls.forEach((call,index)=>{
      const {row,button}=clipRow(call,call.clip_number-1,identity,()=>player.choose(index));
      config.decorateRow?.(call,row);buttons.push(button);fragment.append(row);
    });
    list.append(fragment);updateTranscript();
  }
  identity.load().then(()=>{if(calls.length)render(calls);}).catch(()=>{});
  return {render,updateTranscript};
}
globalThis.RadioPlayer = { archive, excerpt, evidence, bindRow, playbackSource };
})();

