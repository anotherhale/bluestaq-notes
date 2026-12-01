import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RichTextEditor } from "./RichTextEditor";

/**
 * The editor's load path must not be mistaken for an edit.
 *
 * `onCanonicalise` means "I rewrote what you gave me while parsing it" —
 * ProseMirror turns `&middot;` into `·` and wraps bare text in `<p>`.
 * `onChange` means "the document changed". TipTap *also* emits one update when
 * it creates the editor, so a load produces both: the canonicalisation first,
 * then an update carrying that same canonical HTML. The workspace adopts the
 * canonical form as its baseline, which is why the second call is harmless —
 * but the split is what lets the workspace tell the two apart at all, and it
 * is why a freshly opened note no longer claims unsaved changes.
 */
const SHOWCASE_BODY =
  "<h1>Q4 Engineering Strategy</h1>" +
  "<p><strong>Owner:</strong> Alex Morgan &middot; <strong>Status:</strong> agreed</p>";

describe("RichTextEditor — load is not an edit", () => {
  it("reports the canonical form when the loaded HTML is re-serialised", () => {
    const onChange = vi.fn();
    const onCanonicalise = vi.fn();

    render(
      <RichTextEditor value={SHOWCASE_BODY} onChange={onChange} onCanonicalise={onCanonicalise} />,
    );

    expect(onCanonicalise).toHaveBeenCalledTimes(1);
    const canonical = onCanonicalise.mock.calls[0]![0] as string;
    expect(canonical).not.toBe(SHOWCASE_BODY);
    expect(canonical).toContain("·");
  });

  it("does not canonicalise a value the editor already represents exactly", () => {
    const onCanonicalise = vi.fn();

    render(
      <RichTextEditor
        value="<p>Plain body</p>"
        onChange={() => {}}
        onCanonicalise={onCanonicalise}
      />,
    );

    expect(onCanonicalise).not.toHaveBeenCalled();
  });

  it("treats plain text as a canonicalisation, not an edit", () => {
    const onCanonicalise = vi.fn();

    render(
      <RichTextEditor
        value="plain text body"
        onChange={() => {}}
        onCanonicalise={onCanonicalise}
      />,
    );

    expect(onCanonicalise).toHaveBeenCalledWith("<p>plain text body</p>");
  });

  it("canonicalises again when a different note is loaded into the same editor", () => {
    const onCanonicalise = vi.fn();
    // Passed as JS constants, not JSX attributes: JSX decodes `&middot;` at
    // compile time, which would hand the editor an already-canonical string and
    // hide the behaviour under test.
    const first = "<p>First</p>";
    const second = "<p>Second &middot; note</p>";
    const { rerender } = render(
      <RichTextEditor value={first} onChange={() => {}} onCanonicalise={onCanonicalise} />,
    );
    expect(onCanonicalise).not.toHaveBeenCalled();

    rerender(
      <RichTextEditor value={second} onChange={() => {}} onCanonicalise={onCanonicalise} />,
    );

    expect(onCanonicalise).toHaveBeenCalledTimes(1);
    expect(onCanonicalise.mock.calls[0]![0]).toContain("·");
  });
});
