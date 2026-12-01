import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { downloadBlob } from "./download";

describe("downloadBlob", () => {
  let createObjectURL: ReturnType<typeof vi.fn>;
  let revokeObjectURL: ReturnType<typeof vi.fn>;
  let clicks: HTMLAnchorElement[];

  beforeEach(() => {
    createObjectURL = vi.fn(() => "blob:fake-url");
    revokeObjectURL = vi.fn();
    // jsdom does not implement the object-URL API; install a minimal stand-in.
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    clicks = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicks.push(this);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("clicks a download anchor wired to the blob and filename", () => {
    downloadBlob(new Blob(["a,b\r\n"], { type: "text/csv" }), "audit-events-1.csv");

    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(clicks).toHaveLength(1);
    expect(clicks[0]?.download).toBe("audit-events-1.csv");
    expect(clicks[0]?.href).toBe("blob:fake-url");
  });

  it("revokes the object URL on a later tick, not before the browser can read the blob", () => {
    vi.useFakeTimers();
    downloadBlob(new Blob(["x"]), "f.csv");
    // Still alive immediately after the click: revoking now could abort the
    // download in a browser that has not consumed the blob yet.
    expect(revokeObjectURL).not.toHaveBeenCalled();
    vi.runAllTimers();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake-url");
    vi.useRealTimers();
  });

  it("revokes the object URL immediately if the click throws", () => {
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {
      throw new Error("click failed");
    });
    expect(() => downloadBlob(new Blob(["x"]), "f.csv")).toThrow("click failed");
    // No download started, so nothing can leak: revoke at once rather than defer.
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake-url");
  });
});
