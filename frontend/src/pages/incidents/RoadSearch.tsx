/**
 * Search the simulated road segments by name (Bangla or English as in OpenStreetMap).
 * Purely local: filters the network already loaded for the map, so it sends no requests.
 */

import { Search } from "lucide-react";
import { useId, useMemo, useState } from "react";
import type { RoadFeature } from "@/api/types";
import { cx, inputClass } from "@/components/ui";
import { roadName } from "@/lib/format";

export function RoadSearch({ roads, onPick, label = "Find a road by name" }: { roads: RoadFeature[]; onPick: (roadId: string) => void; label?: string }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const id = useId();

  const results = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (needle.length < 2) return [];
    const seen = new Map<string, RoadFeature>();
    for (const f of roads) {
      const n = roadName(f.properties);
      if (!f.properties.road_name || !n.toLowerCase().includes(needle)) continue;
      // one entry per name and class; a long road has many segments, prefer the busiest class
      const key = `${n}|${f.properties.highway_class}`;
      if (!seen.has(key)) seen.set(key, f);
      if (seen.size >= 30) break;
    }
    return [...seen.values()].slice(0, 8);
  }, [q, roads]);

  function pick(f: RoadFeature) {
    onPick(f.properties.road_id);
    setQ(roadName(f.properties));
    setOpen(false);
  }

  return (
    <div className="relative">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-ink-3" aria-hidden />
      <input
        id={id}
        type="search"
        role="combobox"
        aria-expanded={open && results.length > 0}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        placeholder={label}
        className={cx(inputClass, "pl-8")}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => window.setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (!results.length) return;
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((a) => Math.min(results.length - 1, a + 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(0, a - 1));
          } else if (e.key === "Enter") {
            e.preventDefault();
            pick(results[active]);
          } else if (e.key === "Escape") setOpen(false);
        }}
      />
      {open && q.trim().length >= 2 && (
        <ul id={`${id}-list`} role="listbox" className="absolute inset-x-0 top-10 z-30 max-h-64 overflow-y-auto rounded-[var(--radius-md)] border border-line bg-surface py-1 shadow-[var(--shadow-pop)]">
          {results.length === 0 ? (
            <li className="px-3 py-2 text-[12.5px] text-ink-3">No named road matches. You can also click a road on the map.</li>
          ) : (
            results.map((f, i) => (
              <li
                key={f.properties.road_id}
                role="option"
                aria-selected={i === active}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(f);
                }}
                className={cx("cursor-pointer px-3 py-1.5 text-[13px]", i === active ? "bg-accent-soft text-ink" : "text-ink-2 hover:bg-surface-2")}
              >
                <span className="block truncate">{roadName(f.properties)}</span>
                <span className="block text-[11.5px] text-ink-3 capitalize">{f.properties.highway_class.replace(/_/g, " ")}</span>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
