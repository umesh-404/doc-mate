import { describe, expect, it } from "vitest";
import { cn } from "@/lib/utils";

describe("cn", () => {
  it("keeps a text colour next to a custom font size", () => {
    expect(cn("text-on-primary", "text-dense")).toBe("text-on-primary text-dense");
  });
  it("still resolves real conflicts", () => {
    expect(cn("text-ink", "text-critical")).toBe("text-critical");
    expect(cn("text-dense", "text-label")).toBe("text-label");
    expect(cn("h-control", "h-8")).toBe("h-8");
  });
});
