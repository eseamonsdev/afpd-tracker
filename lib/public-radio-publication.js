// Publication limits are independent of collection and transcription.
// Dates are inclusive Mountain Time archive dates, not UTC dates.
export const PUBLIC_RADIO_THROUGH = Object.freeze({
  6001: "2026-12-08",
  6036: "2026-12-08"
});

export function radioDateIsPublic(talkgroup, date) {
  const through = PUBLIC_RADIO_THROUGH[talkgroup];
  return !through || date <= through;
}

// Apply the same policy to direct website requests, including R2 audio fallback.
export function unpublishedRadioPath(pathname) {
  const match = /^\/records\/openmhz\/openmhz-afpd-(car-to-car|law-2|6036)-(\d{4}-\d{2}-\d{2})(?:\/|$)/.exec(pathname);
  const talkgroups = { "car-to-car": 6001, "law-2": 5922, "6036": 6036 };
  return Boolean(match && !radioDateIsPublic(talkgroups[match[1]], match[2]));
}
