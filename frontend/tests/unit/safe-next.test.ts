import { describe, expect, it } from "vitest";
import { safeNext } from "@/lib/session-home";

describe("safeNext (login next= target)", () => {
  it("keeps paths on this site", () => {
    expect(safeNext("/doctor")).toBe("/doctor");
    expect(safeNext("/doctor/patients/abc?visit=1#top")).toBe("/doctor/patients/abc?visit=1#top");
  });

  it.each([
    null,
    "",
    "doctor",
    "https://evil.example/",
    "//evil.example",
    "/\\evil.example",
    "/%5Cevil.example".replace("%5C", "\\"),
    "/\t/evil.example",
    "/\n/evil.example",
    "\\/evil.example",
    "/login",
    "/login?next=/doctor",
  ])("refuses %j", (raw) => {
    expect(safeNext(raw)).toBeNull();
  });

  it("resolves the browser's way before checking the origin", () => {
    // What the old prefix check let through: the browser reads it as //evil.example.
    expect(new URL("/\\evil.example", "https://app.example").origin).toBe("https://evil.example");
    expect(safeNext("/\\evil.example")).toBeNull();
  });
});
