// Expose only named officer portraits, thumbnails, and published photo galleries and résumé snapshots.
export async function r2OfficerPhoto(request, bucket) {
  const path = new URL(request.url).pathname;
  const thumbnail = /^\/officer-photos\/thumbnails\/[a-z0-9]+(?:-[a-z0-9]+)*-thumbnail\.webp$/.test(path);
  const portrait = /^\/officer-photos\/[a-z0-9]+(?:-[a-z0-9]+)*-photo\.(?:jpe?g|png|webp)$/.test(path);
  const gallery = /^\/officer-media\/[a-z0-9]+(?:-[a-z0-9]+)*\/photos\/[a-z0-9]+(?:-[a-z0-9]+)*\.(?:jpe?g|png|webp)$/.test(path);
  const choatesGraduation = path === "/officer-media/delton-l-choates/photos/delton-l-choates-uvu-police-academy-graduation_2026-05-14.jpg";
  const resume = path === "/officer-media/delton-l-choates/delton-l-choates-bold-pro-resume-snapshot-2026-12-08.pdf";
  const hagerGallery = /^\/jacob-w-hager\/photos\/jacob-w-hager-ceremonial-oath-of-office-0[1-4]\.jpeg$/.test(path);
  const marrottAward = path === "/kirienn-a-marrott/photos/kirienn-a-marrott-north-valley-pd-award.jpg" || path === "/kirienn-a-marrott/photos/kirienn-a-marrott-north-valley-pd-award-close-up.png";
  const group = /^\/officer-photos\/group\/[a-z0-9]+(?:-[a-z0-9]+)*\.(?:jpe?g|png|webp)$/.test(path);
  const hazardGallery = /^\/citizen-provided\/gregory-hazard\/afpd-parking-lot\/gregory-hazard-afpd-parking-lot-(?:2024-04-02-image-[12]|2024-04-(?:14|19)|2024-04-20-image-[12]|2024-05-08-image-1|2024-12-20|2025-03-18|2025-04-04)\.png$/.test(path);
  if (!bucket || !(thumbnail || portrait || gallery || choatesGraduation || resume || hagerGallery || marrottAward || group || hazardGallery)) return null;
  if (!["GET", "HEAD"].includes(request.method)) return new Response(null, {status: 405, headers: {Allow: "GET, HEAD"}});
  const object = await bucket.get(path.slice(1));
  if (!object) return null;
  const headers = new Headers({
    "Content-Type": resume ? "application/pdf" : thumbnail ? "image/webp" : path.endsWith('.png') ? "image/png" : path.endsWith('.webp') ? "image/webp" : "image/jpeg",
    "Content-Length": String(object.size),
    "Cache-Control": "public, max-age=86400",
    "ETag": object.httpEtag
  });
  return new Response(request.method === "HEAD" ? null : object.body, {headers});
}
