/**
 * Trigger a browser download of an in-memory blob, using a temporary anchor and
 * a short-lived object URL. Kept out of the component so the DOM side effect is
 * isolated and testable, and so the audit log stays focused on the API contract.
 *
 * The object URL is revoked immediately after the click: browsers copy the blob
 * synchronously on the click, so waiting longer only risks leaking the URL. If
 * `URL.createObjectURL` is unavailable (a non-browser environment) this throws,
 * letting the caller surface an honest failure rather than silently doing
 * nothing.
 */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.rel = "noopener";
    // Not attached to the document: a detached anchor's click still downloads in
    // every supported browser and avoids a visible flash in the DOM.
    anchor.click();
  } finally {
    URL.revokeObjectURL(url);
  }
}
