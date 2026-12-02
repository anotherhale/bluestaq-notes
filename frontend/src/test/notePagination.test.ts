import { describe, expect, it } from "vitest";

import { FAKE_ALICE, FAKE_BOB, FakeApiClient } from "./fakeApiClient";

/**
 * The fake's note list is the only place the UI's paging is exercised without a
 * network, so it has to page the way `GET /notes` does: a window of `limit`
 * rows at `offset`, a `total` describing the whole authorized set, and a total
 * order so an offset means the same thing on every request.
 */
function seedNotes(client: FakeApiClient, ownerId: string, count: number): string[] {
  return Array.from(
    { length: count },
    (_, index) => client.seedNote(ownerId, `Note ${String(index + 1).padStart(2, "0")}`).id,
  );
}

function setup(count = 33) {
  const client = new FakeApiClient();
  client.selectIdentity(FAKE_ALICE);
  const ids = seedNotes(client, FAKE_ALICE, count);
  return { client, ids };
}

describe("FakeApiClient note paging", () => {
  it("returns one page and the size of the whole set by default", async () => {
    const { client, ids } = setup(33);

    const page = await client.listNotes();

    // The route's DEFAULT_PAGE_SIZE, not "everything the fake happens to hold".
    expect(page.items).toHaveLength(20);
    expect(page.items.map((note) => note.id)).toEqual(ids.slice(0, 20));
    expect(page.meta).toEqual({ total: 33, limit: 20, offset: 0 });
  });

  it("honours limit and offset and reports the window it actually served", async () => {
    const { client, ids } = setup(33);

    const page = await client.listNotes({ limit: 5, offset: 10 });

    expect(page.items.map((note) => note.id)).toEqual(ids.slice(10, 15));
    expect(page.meta).toEqual({ total: 33, limit: 5, offset: 10 });
  });

  it("returns a short final page and an empty page past the end", async () => {
    const { client, ids } = setup(33);

    const final = await client.listNotes({ limit: 20, offset: 20 });
    expect(final.items.map((note) => note.id)).toEqual(ids.slice(20));
    // 13 notes, not 20: the total stays authoritative for "is there more".
    expect(final.items).toHaveLength(13);
    expect(final.meta).toEqual({ total: 33, limit: 20, offset: 20 });

    const beyond = await client.listNotes({ limit: 20, offset: 40 });
    expect(beyond.items).toEqual([]);
    expect(beyond.meta).toEqual({ total: 33, limit: 20, offset: 40 });
  });

  it("pages a total order: consecutive windows partition the full list exactly", async () => {
    const { client, ids } = setup(33);

    const whole = await client.listNotes({ limit: 100 });
    const paged: string[] = [];
    for (let offset = 0; offset < 40; offset += 7) {
      const page = await client.listNotes({ limit: 7, offset });
      paged.push(...page.items.map((note) => note.id));
    }

    // Seeded notes share a timestamp; without the id tie-break the windows
    // could overlap or skip rows between requests.
    expect(paged).toEqual(whole.items.map((note) => note.id));
    expect(paged).toEqual(ids);
    expect(new Set(paged).size).toBe(paged.length);
  });

  it("counts only the caller's authorized set in total", async () => {
    const { client } = setup(3);
    const bobNote = client.seedNote(FAKE_BOB, "Bob private");
    client.seedPermission(bobNote.id, FAKE_ALICE, "read");

    const owned = await client.listNotes({ view: "owned", limit: 2 });
    expect(owned.meta.total).toBe(3);

    const all = await client.listNotes({ view: "all", limit: 2 });
    expect(all.meta.total).toBe(4);
    expect(all.items).toHaveLength(2);
    expect(all.items.every((note) => note.owner_id === FAKE_ALICE)).toBe(true);
  });

  it("rejects a limit below one and a negative offset, as the route does", async () => {
    const { client } = setup(3);

    await expect(client.listNotes({ limit: 0 })).rejects.toMatchObject({ status: 422 });
    await expect(client.listNotes({ offset: -1 })).rejects.toMatchObject({ status: 422 });
  });
});
