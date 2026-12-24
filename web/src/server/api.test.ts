import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getEmployee, terminateEmployee } from "@/generated/api";
import { callApi } from "./api";

vi.mock("@/env", () => ({ env: { API_INTERNAL_URL: "http://api:8000" } }));
vi.mock("next/headers", () => ({
  headers: async () =>
    new Headers({
      cookie: "other=1; __Host-hr_session=token; more=2",
      origin: "https://hr.example.com",
      "x-forwarded-for": "203.0.113.9",
      authorization: "Bearer not-for-the-api",
    }),
}));

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => vi.stubGlobal("fetch", fetchMock));
afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

const read = () =>
  callApi((client) => getEmployee({ client, path: { id: 7 } }));

function answer(status: number, body: unknown) {
  fetchMock.mockResolvedValue(Response.json(body, { status }));
}

describe("callApi", () => {
  it("calls the API as the user, with the session cookie, origin and client IP only", async () => {
    answer(200, { id: 7 });
    await expect(
      callApi((client) => terminateEmployee({ client, path: { id: 7 } })),
    ).resolves.toEqual({ id: 7 });
    const request = fetchMock.mock.calls[0]![0] as Request;
    expect(request.method).toBe("POST");
    expect(request.url).toBe("http://api:8000/api/employees/7/terminate");
    expect(request.headers.get("cookie")).toBe("__Host-hr_session=token");
    expect(request.headers.get("origin")).toBe("https://hr.example.com");
    expect(request.headers.get("x-forwarded-for")).toBe("203.0.113.9");
    expect(request.headers.get("authorization")).toBeNull();
  });

  it("turns an expected failure into a ServiceError", async () => {
    const fieldErrors = { username: ["This username is already taken"] };
    answer(409, { code: "CONFLICT", message: "Taken", fieldErrors });
    await expect(read()).rejects.toMatchObject({
      name: "ServiceError",
      code: "CONFLICT",
      message: "Taken",
      fieldErrors,
    });
  });

  it("turns a lost session into an AuthError", async () => {
    answer(401, { code: "UNAUTHENTICATED", message: "Sign in" });
    await expect(read()).rejects.toMatchObject({
      name: "AuthError",
      code: "UNAUTHENTICATED",
    });
  });

  it("anything else is unexpected: INTERNAL, or no answer", async () => {
    answer(500, { code: "INTERNAL", message: "Something went wrong." });
    await expect(read()).rejects.toThrow("The API failed: 500");
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    await expect(read()).rejects.toThrow("The API failed: no answer");
  });
});
