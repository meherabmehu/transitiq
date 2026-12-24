/**
 * Search box for places people know: named roads of the study network and named hospitals
 * (both real OpenStreetMap data). No ids or coordinates are ever typed by the user.
 */

import { Building2, MapPin, Search, X } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useFacilities, useNetwork } from "@/api/queries";
import { cx, inputClass } from "@/components/ui";

export interface Place {
  lon: number;
  lat: number;
  label: string;
  kind: "road" | "hospital" | "map";
  /** set for hospitals */
  hospitalId?: string;
}

export function usePlaces(): Place[] {
  const network = useNetwork();
  const facilities = useFacilities(true);
  return useMemo(() => {
    const out: Place[] = [];
    // one entry per road name: the midpoint of its longest segment
    const best = new Map<string, { len: number; c: [number, number] }>();
    network.data?.features.forEach((f) => {
      const name = f.properties.road_name?.trim();
      if (!name || f.properties.is_junction_connector) return;
      const len = f.properties.length_m;
      const prev = best.get(name);
      if (!prev || len > prev.len) {
        const cs = f.geometry.coordinates;
        best.set(name, { len, c: cs[Math.floor(cs.length / 2)] });
      }
    });
    best.forEach((v, name) => out.push({ lon: v.c[0], lat: v.c[1], label: name, kind: "road" }));
    facilities.data?.features.forEach((f) => {
      const p = f.properties;
      const name = (p.name ?? p.name_en ?? p.name_bn) as string | null | undefined;
      if (!name) return;
      out.push({
        lon: f.geometry.coordinates[0],
        lat: f.geometry.coordinates[1],
        label: name,
        kind: "hospital",
        hospitalId: typeof p.hospital_id === "string" ? p.hospital_id : undefined,
      });
    });
    return out.sort((a, b) => a.label.localeCompare(b.label));
  }, [network.data, facilities.data]);
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function LocationSearch({
  id,
  label,
  value,
  onSelect,
  onClear,
  placeholder = "Search a road or hospital",
  only,
}: {
  id: string;
  label: string;
  value: Place | null;
  onSelect: (p: Place) => void;
  onClear?: () => void;
  placeholder?: string;
  only?: Place["kind"];
}) {
  const places = usePlaces();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const q = useDebounced(text.trim().toLowerCase(), 180);
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);

  const results = useMemo(() => {
    if (q.length < 2) return [];
    return places
      .filter((p) => (!only || p.kind === only) && p.label.toLowerCase().includes(q))
      .sort((a, b) => Number(!a.label.toLowerCase().startsWith(q)) - Number(!b.label.toLowerCase().startsWith(q)))
      .slice(0, 8);
  }, [places, q, only]);

  useEffect(() => setActive(0), [q]);

  function choose(p: Place) {
    onSelect(p);
    setText("");
    setOpen(false);
  }

  if (value) {
    return (
      <div className="flex flex-col gap-1">
        <span className="text-[12.5px] font-medium text-ink-2">{label}</span>
        <div className="flex h-9 items-center gap-2 rounded-[var(--radius-md)] border border-line-strong bg-surface-2 px-2.5 text-[13.5px]">
          {value.kind === "hospital" ? <Building2 className="size-4 shrink-0 text-ink-3" aria-hidden /> : <MapPin className="size-4 shrink-0 text-ink-3" aria-hidden />}
          <span className="min-w-0 flex-1 truncate" title={value.label}>
            {value.label}
          </span>
          {onClear && (
            <button
              type="button"
              aria-label={`Clear ${label.toLowerCase()}`}
              onClick={() => {
                onClear();
                window.setTimeout(() => inputRef.current?.focus(), 0);
              }}
              className="rounded p-0.5 text-ink-3 hover:bg-sunken hover:text-ink"
            >
              <X className="size-4" />
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="relative flex flex-col gap-1">
      <label htmlFor={id} className="text-[12.5px] font-medium text-ink-2">
        {label}
      </label>
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
        <input
          ref={inputRef}
          id={id}
          role="combobox"
          aria-expanded={open && results.length > 0}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && results[active] ? `${listId}-${active}` : undefined}
          autoComplete="off"
          className={cx(inputClass, "pl-8")}
          placeholder={placeholder}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => window.setTimeout(() => setOpen(false), 120)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setActive((a) => Math.min(a + 1, results.length - 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setActive((a) => Math.max(a - 1, 0));
            } else if (e.key === "Enter" && results[active]) {
              e.preventDefault();
              choose(results[active]);
            } else if (e.key === "Escape") setOpen(false);
          }}
        />
      </div>
      {open && q.length >= 2 && (
        <ul
          id={listId}
          role="listbox"
          className="scroll-thin absolute top-full z-30 mt-1 max-h-64 w-full overflow-y-auto rounded-[var(--radius-md)] border border-line bg-surface py-1 shadow-[var(--shadow-pop)]"
        >
          {results.length === 0 ? (
            <li className="px-3 py-2 text-[12.5px] text-ink-3">No named road or hospital matches. You can also click the map.</li>
          ) : (
            results.map((p, i) => (
              <li
                key={`${p.kind}:${p.label}:${i}`}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === active}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(p);
                }}
                onMouseEnter={() => setActive(i)}
                className={cx("flex cursor-pointer items-center gap-2 px-3 py-1.5 text-[13px]", i === active ? "bg-accent-soft text-ink" : "text-ink-2")}
              >
                {p.kind === "hospital" ? <Building2 className="size-3.5 shrink-0 text-ink-3" aria-hidden /> : <MapPin className="size-3.5 shrink-0 text-ink-3" aria-hidden />}
                <span className="min-w-0 flex-1 truncate">{p.label}</span>
                <span className="text-[11px] text-ink-3">{p.kind === "hospital" ? "Hospital" : "Road"}</span>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
