/**
 * Trigger a browser download of an in-memory blob, using a temporary anchor and
 * an object URL. Kept out of the component so the DOM side effect is isolated
 * and testable, and so the audit log stays focused on the API contract.
 *
 * The anchor is clicked synchronously (in direct response to the user's click,
 * so popup/download permissions apply), then the object URL is revoked on a
 * later tick. Revoking on the same tick as the click is unsafe: the download is
 * not guaranteed to have read the blob yet, and some browsers abort it. Deferring
 * the revoke keeps the URL alive long enough to be consumed while still bounding
 * its lifetime so it cannot leak. If `URL.createObjectURL` is unavailable (a
 * non-browser environment) this throws, letting the caller surface an honest
 * failure rather than silently doing nothing.
 */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const revoke = (): void => URL.revokeObjectURL(url);
  try {
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.rel = "noopener";
    // Not attached to the document: a detached anchor's click still downloads in
    // every supported browser and avoids a visible flash in the DOM.
    anchor.click();
  } catch (error) {
    // The download never started, so nothing needs the URL: revoke now.
    revoke();
    throw error;
  }
  // The click succeeded; let the browser consume the blob before revoking.
  setTimeout(revoke, 0);
}
