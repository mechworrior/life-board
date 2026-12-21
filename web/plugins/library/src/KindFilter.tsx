import { groupItems } from "./collectible";
import type { NewKind } from "./lib";
import { inputCls, secondaryBtn } from "./ui";

// "" is every kind.
export type KindChoice = "" | NewKind;
export type GroupBy = "franchise" | "line";

const CHOICES: { value: KindChoice; label: string }[] = [
  { value: "", label: "All" },
  { value: "book", label: "Books" },
  { value: "figure", label: "Figures" },
  { value: "goods", label: "Goods" },
];

// Figures and goods are listed in groups; books and the mixed list stay as they were.
export const isGrouped = (kind: KindChoice) =>
  kind === "figure" || kind === "goods";

export function KindFilter({
  kind,
  onKind,
  group,
  onGroup,
}: {
  kind: KindChoice;
  onKind: (kind: KindChoice) => void;
  group: GroupBy;
  onGroup: (group: GroupBy) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <fieldset aria-label="Kind" className="flex gap-1">
        {CHOICES.map(({ value, label }) => (
          <button
            key={value}
            type="button"
            aria-pressed={kind === value}
            className={`${secondaryBtn} ${kind === value ? "bg-neutral-100 font-semibold" : ""}`}
            onClick={() => onKind(value)}
          >
            {label}
          </button>
        ))}
      </fieldset>
      {isGrouped(kind) && (
        <select
          aria-label="Group by"
          className={`${inputCls} w-auto`}
          value={group}
          onChange={(e) => onGroup(e.target.value as GroupBy)}
        >
          <option value="franchise">Group by franchise</option>
          <option value="line">
            {kind === "goods" ? "Group by type" : "Group by line"}
          </option>
        </select>
      )}
    </div>
  );
}

/** The items as the page lists them: in named groups for figures and goods, else in one. */
export function listed<T extends Parameters<typeof groupItems>[0][number]>(
  items: T[],
  kind: KindChoice,
  group: GroupBy,
) {
  if (!isGrouped(kind)) return [{ name: null as string | null, items }];
  return groupItems(items, group).map((g) => ({
    name: g.name || (group === "franchise" ? "No franchise" : "No line"),
    items: g.items,
  }));
}
