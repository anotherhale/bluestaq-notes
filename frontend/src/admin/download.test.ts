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

  it("revokes the object URL after the click so it cannot leak", () => {
    downloadBlob(new Blob(["x"]), "f.csv");
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake-url");
  });

  it("revokes the object URL even if the click throws", () => {
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {
      throw new Error("click failed");
    });
    expect(() => downloadBlob(new Blob(["x"]), "f.csv")).toThrow("click failed");
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:fake-url");
  });
});
