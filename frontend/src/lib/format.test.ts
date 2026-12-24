import { describe, expect, it } from "vitest";
import { congestion, fmtDistance, fmtDuration, fmtNum, fmtPct, fmtSigned, plural, roadName } from "./format";

describe("number formatting", () => {
  it("shows a dash for missing values", () => {
    expect(fmtNum(null)).toBe("—");
    expect(fmtNum(Number.NaN)).toBe("—");
    expect(fmtSigned(undefined)).toBe("—");
    expect(fmtPct(null)).toBe("—");
  });

  it("signs changes with a real minus and never prints −0", () => {
    expect(fmtSigned(12.34, 1)).toBe("+12.3");
    expect(fmtSigned(-336.2, 0)).toBe("−336");
    expect(fmtSigned(-0.2, 0)).toBe("0");
    expect(fmtSigned(0.04, 1)).toBe("0");
    expect(fmtSigned(5, 0, "veh·h")).toBe("+5 veh·h");
  });

  it("formats percentages, distances and durations", () => {
    expect(fmtPct(15.234, 1, true)).toBe("+15.2 %");
    expect(fmtPct(-5.2, 1, true)).toBe("-5.2 %");
    expect(fmtDistance(1530)).toMatch(/1\.5\s?km/);
    expect(fmtDuration(55)).toMatch(/55\s?s/);
  });

  it("pluralises", () => {
    expect(plural(1, "road")).toBe("1 road");
    expect(plural(10, "road")).toBe("10 roads");
  });
});

describe("plain-language road names", () => {
  it("uses the OSM name when present", () => {
    expect(roadName({ road_name: " Airport Road ", highway_class: "primary", is_junction_connector: false })).toBe("Airport Road");
  });
  it("describes unnamed segments instead of showing an id", () => {
    expect(roadName({ road_name: null, highway_class: "primary", is_junction_connector: false })).toBe("Unnamed primary road");
    expect(roadName({ road_name: "", highway_class: "trunk_link", is_junction_connector: true })).toBe("Junction connector");
    expect(roadName(undefined)).toBe("Unknown road");
  });
});

describe("congestion levels", () => {
  it("maps every backend level, and unknown values to 'no reading'", () => {
    for (const lvl of [-1, 0, 1, 2, 3, 4]) expect(congestion(lvl).label).toBeTruthy();
    expect(congestion(null).label).toBe(congestion(-1).label);
  });
});
