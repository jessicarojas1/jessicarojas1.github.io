import { describe, expect, it } from "vitest";
import { ApiError, UserError } from "../src/api";
import { due, useDates } from "../src/format";
import { inkOn, readable } from "../src/session";
import { message } from "../src/ui";

const light = (hex: string) => [1, 3, 5].map((i) => { const c = parseInt(hex.slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i]!, 0);
const contrast = (a: string, b: string) => { const [x, y] = [light(a), light(b)].sort((p, q) => q - p) as [number, number]; return (x + 0.05) / (y + 0.05); };

describe("deadlines count calendar days", () => {
  const now = Date.parse("2026-03-10T20:00:00Z");
  useDates({ timezone: "UTC", prefs: {}, organization: { timezone: "UTC" } } as never);
  it.each([
    ["2026-03-10T23:59:00Z", "Due today"], ["2026-03-11T08:00:00Z", "Due tomorrow"], ["2026-03-12T19:00:00Z", "Due in 2 days"],
    ["2026-03-10T19:00:00Z", "Overdue"], ["2026-03-09T19:00:00Z", "1 day overdue"], ["2026-03-07T21:00:00Z", "3 days overdue"], [null, "No deadline"],
  ])("%s", (at, text) => expect(due(at, now)).toBe(text));
});

describe("brand colours stay readable", () => {
  it.each(["#ffee00", "#ffffff", "#000000", "#1d4ed8", "#c0f0c0", "#7a7a7a"])("%s", (brand) => {
    expect(contrast(readable(brand, [255, 255, 255]), "#ffffff")).toBeGreaterThanOrEqual(4.5);
    expect(contrast(readable(brand, [28, 37, 49]), "#1c2531")).toBeGreaterThanOrEqual(4.5);
    expect(contrast(inkOn(brand), brand)).toBeGreaterThanOrEqual(4.5);
  });
});

describe("messages", () => {
  it("shows texts written for people and hides technical ones", () => {
    expect(message(new UserError("Choose an image smaller than 500 KB."))).toContain("500 KB");
    expect(message(new TypeError("x is undefined"))).not.toContain("undefined");
    expect(message(new ApiError(500, "internal", "Something failed.", null, "abc"))).toContain("Reference: abc");
  });
});
