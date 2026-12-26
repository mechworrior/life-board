import type { LibraryItemOut } from "@lifeboard/api-client";
import { useState } from "react";
import { useItems } from "./api";
import { ItemDetail } from "./ItemDetail";
import {
  type GroupBy,
  type KindChoice,
  KindFilter,
  listed,
} from "./KindFilter";
import { ListThumb } from "./PhotoStrip";
import { ExportLinks, type Section, SectionSwitch, Spend } from "./Spend";
import {
  CopyNote,
  inputCls,
  itemTitle,
  QuantityChip,
  StatusChip,
  secondaryBtn,
  subline,
  UnsentChip,
  useDebounced,
} from "./ui";

export default function MobilePage() {
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<LibraryItemOut | null>(null);
  const [kind, setKind] = useState<KindChoice>("");
  const [section, setSection] = useState<Section>("items");
  // Only what is on order: where "Did it arrive?" and "Payment due" lead.
  const [onOrder, setOnOrder] = useState(false);
  const [group, setGroup] = useState<GroupBy>("franchise");
  const q = useDebounced(search);
  const items = useItems({ q, kind, status: onOrder ? "preordered" : "" });

  if (selected) {
    return (
      // z-50: above the shell's tab bar (z-40), which would cover the buttons
      <div className="fixed inset-0 z-50 overflow-y-auto bg-background p-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <ItemDetail
          key={selected.id}
          item={selected}
          onClose={() => setSelected(null)}
        />
      </div>
    );
  }

  if (section === "spend")
    return (
      <section className="space-y-3">
        <SectionSwitch section={section} onSection={setSection} />
        <Spend />
        <ExportLinks />
      </section>
    );

  return (
    <section className="space-y-3">
      <SectionSwitch section={section} onSection={setSection} />
      <input
        type="search"
        // biome-ignore lint/a11y/noAutofocus: the page opens on search
        autoFocus
        aria-label="Search"
        placeholder="Search"
        className={inputCls}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <KindFilter
        kind={kind}
        onKind={setKind}
        group={group}
        onGroup={setGroup}
      />
      <button
        type="button"
        aria-pressed={onOrder}
        className={`${secondaryBtn} ${onOrder ? "bg-neutral-100 font-semibold" : ""}`}
        onClick={() => setOnOrder(!onOrder)}
      >
        On order
      </button>
      <CopyNote offline={items.data?.offline} />
      {items.isPending && <p>Loading...</p>}
      {items.isError && <p role="alert">Could not load the library.</p>}
      {items.data && items.data.items.length === 0 && <p>No items found.</p>}
      {listed(items.data?.items ?? [], kind, group).map(
        ({ name, items: rows }) => (
          <div key={name ?? ""}>
            {name !== null && <h3 className="pt-2 font-semibold">{name}</h3>}
            <ul className="divide-y">
              {rows.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="flex w-full items-center justify-between gap-2 py-3 text-left"
                    onClick={() => setSelected(item)}
                  >
                    <span className="flex min-w-0 items-center gap-3">
                      <ListThumb itemId={item.id} size={48} />
                      <span>
                        <span className="block text-base">
                          {itemTitle(item)}
                        </span>
                        <span className="block text-xs text-neutral-500">
                          {subline(item)}
                        </span>
                      </span>
                    </span>
                    <span className="flex flex-wrap justify-end gap-1">
                      <UnsentChip item={item} />
                      <QuantityChip item={item} />
                      <StatusChip status={item.status} />
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ),
      )}
      <ExportLinks />
    </section>
  );
}
