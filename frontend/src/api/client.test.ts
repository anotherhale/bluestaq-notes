import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HttpNotesApi } from "./client";
import { ApiError } from "./errors";

/** Build a fake Response with a JSON body. */
function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

describe("HttpNotesApi", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the demo identity header once an identity is selected", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { id: "u1", email: "a@b.c", display_name: "A", status: "active" }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("11111111-1111-1111-1111-111111111111");

    await api.getCurrentUser();

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = init.headers as Record<string, string>;
    expect(headers["X-Demo-User-ID"]).toBe("11111111-1111-1111-1111-111111111111");
  });

  it("probes for an ambient session without the demo header and fails closed", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(401, {
        error: { code: "unauthenticated", message: "authentication required" },
      }),
    );
    const api = new HttpNotesApi("http://backend.test");

    expect(await api.getCurrentUser()).toBeNull();

    await expect(api.listNotes()).rejects.toMatchObject({
      status: 401,
      code: "unauthenticated",
    });
    // Exactly one probe (/me) is allowed; authenticated calls never fire without
    // either a demo identity or a proven session.
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://backend.test/api/v1/me");
    const headers = init.headers as Record<string, string>;
    expect(headers["X-Demo-User-ID"]).toBeUndefined();
  });

  it("parses the backend error envelope into an ApiError", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        409,
        {
          error: {
            code: "conflict",
            message: "note has been modified by another client; current version is 3",
            details: [{ loc: ["body", "version"], msg: "stale", type: "conflict" }],
          },
          request_id: "req-123",
        },
        { "X-Request-ID": "req-123" },
      ),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    const error = await api.getNote("note-1").catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.status).toBe(409);
    expect(apiError.code).toBe("conflict");
    expect(apiError.isConflict).toBe(true);
    expect(apiError.requestId).toBe("req-123");
    expect(apiError.details[0]?.loc).toEqual(["body", "version"]);
  });

  it("returns undefined for a 204 No Content response", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }));
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    await expect(api.deleteNote("note-1")).resolves.toBeUndefined();
  });

  it("treats a 404 on demo identities as 'demo disabled', not an error", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(404, { error: { code: "not_found", message: "not found" } }),
    );
    const api = new HttpNotesApi("http://backend.test");

    const result = await api.getDemoIdentities();

    expect(result.enabled).toBe(false);
    expect(result.items).toEqual([]);
  });

  it("maps a transport failure to a status-0 ApiError", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    const error = await api.listNotes().catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(0);
  });

  it("strips trailing slashes from the configured base URL", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, { items: [], meta: { total: 0, limit: 20, offset: 0 } }));
    const api = new HttpNotesApi("http://backend.test/");
    api.selectIdentity("u1");

    await api.listNotes();

    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe("http://backend.test/api/v1/notes");
  });

  it("uses a same-origin (relative) base URL when VITE_API_BASE_URL is empty", async () => {
    // This is the Docker case: the SPA is served by a reverse proxy that
    // forwards /api to the backend, so requests must be same-origin.
    vi.stubEnv("VITE_API_BASE_URL", "");
    fetchMock.mockResolvedValue(jsonResponse(200, { items: [], meta: { total: 0, limit: 20, offset: 0 } }));
    const api = new HttpNotesApi();
    api.selectIdentity("u1");

    await api.listNotes();

    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe("/api/v1/notes");
  });

  it("encodes search, filter and sort parameters on the list endpoint", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { items: [], meta: { total: 0, limit: 20, offset: 0 } }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    await api.listNotes({
      q: "quarterly report",
      view: "shared",
      folder_id: "folder-1",
      starred: true,
      sort: "title",
    });

    const [url] = fetchMock.mock.calls[0] as [string];
    const parsed = new URL(url);
    expect(parsed.pathname).toBe("/api/v1/notes");
    expect(parsed.searchParams.get("q")).toBe("quarterly report");
    expect(parsed.searchParams.get("view")).toBe("shared");
    expect(parsed.searchParams.get("folder_id")).toBe("folder-1");
    expect(parsed.searchParams.get("starred")).toBe("true");
    expect(parsed.searchParams.get("sort")).toBe("title");
  });

  it("omits empty query parameters entirely", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { items: [], meta: { total: 0, limit: 20, offset: 0 } }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    await api.listNotes({});

    const [url] = fetchMock.mock.calls[0] as [string];
    expect(url).toBe("http://backend.test/api/v1/notes");
  });

  it("calls the star and folder endpoints with the right verbs and paths", async () => {
    // A fresh Response per call: a single mocked Response cannot be read twice.
    fetchMock.mockImplementation(async () => jsonResponse(200, {}));
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    await api.starNote("note-1");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://backend.test/api/v1/notes/note-1/star");
    expect((fetchMock.mock.calls[0]?.[1] as RequestInit).method).toBe("PUT");

    await api.unstarNote("note-1");
    expect((fetchMock.mock.calls[1]?.[1] as RequestInit).method).toBe("DELETE");

    await api.moveNote("note-1", { folder_id: null });
    expect(fetchMock.mock.calls[2]?.[0]).toBe("http://backend.test/api/v1/notes/note-1/folder");
    expect((fetchMock.mock.calls[2]?.[1] as RequestInit).method).toBe("PATCH");
    expect((fetchMock.mock.calls[2]?.[1] as RequestInit).body).toBe(
      JSON.stringify({ folder_id: null }),
    );

    await api.listFolders();
    expect(fetchMock.mock.calls[3]?.[0]).toBe("http://backend.test/api/v1/folders");

    await api.createFolder({ name: "Alpha" });
    expect((fetchMock.mock.calls[4]?.[1] as RequestInit).method).toBe("POST");

    await api.renameFolder("f1", { name: "Beta" });
    expect(fetchMock.mock.calls[5]?.[0]).toBe("http://backend.test/api/v1/folders/f1");
    expect((fetchMock.mock.calls[5]?.[1] as RequestInit).method).toBe("PATCH");

    await api.deleteFolder("f1");
    expect((fetchMock.mock.calls[6]?.[1] as RequestInit).method).toBe("DELETE");
  });

  it("builds the audit-events URL with only the filters that are set", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { items: [], meta: { total: 0, limit: 50, offset: 0 } }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("11111111-1111-1111-1111-111111111111");

    await api.listAuditEvents("org-1", {
      action: "member.role_changed",
      result: "success",
      actor_user_id: "u1",
      limit: 50,
      offset: 100,
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.method).toBe("GET");
    const parsed = new URL(url);
    expect(parsed.pathname).toBe("/api/v1/organizations/org-1/audit-events");
    expect(parsed.searchParams.get("action")).toBe("member.role_changed");
    expect(parsed.searchParams.get("result")).toBe("success");
    expect(parsed.searchParams.get("actor_user_id")).toBe("u1");
    expect(parsed.searchParams.get("limit")).toBe("50");
    expect(parsed.searchParams.get("offset")).toBe("100");
    // Unset dimensions must not be sent at all (not sent as empty strings).
    expect(parsed.searchParams.has("resource_type")).toBe(false);
    expect(parsed.searchParams.has("correlation_id")).toBe(false);
    expect(parsed.searchParams.has("since")).toBe(false);
    expect(parsed.searchParams.has("until")).toBe(false);
  });

  it("omits the query string entirely when no audit filters are set", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { items: [], meta: { total: 0, limit: 50, offset: 0 } }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("11111111-1111-1111-1111-111111111111");

    await api.listAuditEvents("org-1");

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://backend.test/api/v1/organizations/org-1/audit-events",
    );
  });

  it("url-encodes the organization id in the audit-events path", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, { items: [], meta: { total: 0, limit: 50, offset: 0 } }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("11111111-1111-1111-1111-111111111111");

    await api.listAuditEvents("org/with space");

    expect((fetchMock.mock.calls[0]?.[0] as string).split("?")[0]).toBe(
      "http://backend.test/api/v1/organizations/org%2Fwith%20space/audit-events",
    );
  });

  describe("listUsers", () => {
    it("sends the requested window as query parameters", async () => {
      fetchMock.mockResolvedValue(
        jsonResponse(200, { items: [], meta: { total: 0, limit: 100, offset: 200 } }),
      );
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      await api.listUsers({ limit: 100, offset: 200 });

      const url = new URL(fetchMock.mock.calls[0]?.[0] as string);
      expect(url.pathname).toBe("/api/v1/users");
      expect(url.searchParams.get("limit")).toBe("100");
      expect(url.searchParams.get("offset")).toBe("200");
    });

    it("sends no query string when asked for nothing", async () => {
      fetchMock.mockResolvedValue(
        jsonResponse(200, { items: [], meta: { total: 0, limit: 20, offset: 0 } }),
      );
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      await api.listUsers();

      expect(fetchMock.mock.calls[0]?.[0]).toBe("http://backend.test/api/v1/users");
    });
  });

  describe("exportAuditEvents", () => {
    /** A CSV response with the export's row-count/truncation headers. */
    function csvResponse(
      body: string,
      headers: Record<string, string> = {},
    ): Response {
      return new Response(body, {
        status: 200,
        headers: {
          "Content-Type": "text/csv",
          "Content-Disposition": 'attachment; filename="audit-events-org-1.csv"',
          "X-Audit-Export-Rows": "2",
          "X-Audit-Export-Truncated": "false",
          ...headers,
        },
      });
    }

    it("hits the export path and returns the CSV blob's size and filename", async () => {
      fetchMock.mockResolvedValue(
        csvResponse("occurred_at,action\r\n2026-11-14T09:00:00Z,member.invited\r\n"),
      );
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      const file = await api.exportAuditEvents("org-1");

      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(init.method).toBe("GET");
      expect((url as string).split("?")[0]).toBe(
        "http://backend.test/api/v1/organizations/org-1/audit-events/export",
      );
      expect(file.rowCount).toBe(2);
      expect(file.truncated).toBe(false);
      expect(file.filename).toBe("audit-events-org-1.csv");
      expect(file.blob.size).toBeGreaterThan(0);
    });

    it("forwards filter dimensions but never paging", async () => {
      fetchMock.mockResolvedValue(csvResponse(""));
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      await api.exportAuditEvents("org-1", {
        action: "member.role_changed",
        actor_user_id: "u1",
        limit: 50,
        offset: 100,
      });

      const url = new URL(fetchMock.mock.calls[0]?.[0] as string);
      expect(url.searchParams.get("action")).toBe("member.role_changed");
      expect(url.searchParams.get("actor_user_id")).toBe("u1");
      // An export is the whole (capped) result, not a page: paging is dropped.
      expect(url.searchParams.has("limit")).toBe(false);
      expect(url.searchParams.has("offset")).toBe(false);
    });

    it("reports truncation from the X-Audit-Export-Truncated header", async () => {
      fetchMock.mockResolvedValue(
        csvResponse("x", { "X-Audit-Export-Truncated": "true", "X-Audit-Export-Rows": "10000" }),
      );
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      const file = await api.exportAuditEvents("org-1");

      expect(file.truncated).toBe(true);
      expect(file.rowCount).toBe(10000);
    });

    it("treats an absent row header as zero rather than guessing", async () => {
      const headers = new Headers({ "Content-Type": "text/csv" });
      fetchMock.mockResolvedValue(new Response("x", { status: 200, headers }));
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      const file = await api.exportAuditEvents("org-1");

      expect(file.rowCount).toBe(0);
      expect(file.filename).toBeNull();
    });

    it("surfaces a 403 as an ApiError (viewer without export_audit)", async () => {
      fetchMock.mockResolvedValue(
        jsonResponse(403, { error: { code: "forbidden", message: "you may not export" } }),
      );
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      await expect(api.exportAuditEvents("org-1")).rejects.toMatchObject({
        status: 403,
        code: "forbidden",
      });
    });

    it("url-encodes the organization id in the export path", async () => {
      fetchMock.mockResolvedValue(csvResponse(""));
      const api = new HttpNotesApi("http://backend.test");
      api.selectIdentity("11111111-1111-1111-1111-111111111111");

      await api.exportAuditEvents("org/with space");

      expect((fetchMock.mock.calls[0]?.[0] as string).split("?")[0]).toBe(
        "http://backend.test/api/v1/organizations/org%2Fwith%20space/audit-events/export",
      );
    });
  });

  it("calls the organization and team sharing endpoints with the expected contracts", async () => {
    fetchMock.mockImplementation(async () =>
      jsonResponse(200, { items: [], meta: { total: 0, limit: 0, offset: 0 } }),
    );
    const api = new HttpNotesApi("http://backend.test");
    api.selectIdentity("u1");

    await api.listOrganizations();
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://backend.test/api/v1/organizations");
    await api.listTeams("org/1");
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      "http://backend.test/api/v1/organizations/org%2F1/teams",
    );
    await api.listTeamPermissions("note-1");
    expect(fetchMock.mock.calls[2]?.[0]).toBe(
      "http://backend.test/api/v1/notes/note-1/permissions/teams",
    );
    await api.grantTeamPermission("note-1", { team_id: "team-1", permission: "write" });
    expect(fetchMock.mock.calls[3]?.[0]).toBe(
      "http://backend.test/api/v1/notes/note-1/permissions/teams",
    );
    expect((fetchMock.mock.calls[3]?.[1] as RequestInit).method).toBe("POST");
    expect((fetchMock.mock.calls[3]?.[1] as RequestInit).body).toBe(
      JSON.stringify({ team_id: "team-1", permission: "write" }),
    );
    await api.revokeTeamPermission("note-1", "team-1");
    expect(fetchMock.mock.calls[4]?.[0]).toBe(
      "http://backend.test/api/v1/notes/note-1/permissions/teams/team-1",
    );
    expect((fetchMock.mock.calls[4]?.[1] as RequestInit).method).toBe("DELETE");
  });

});
