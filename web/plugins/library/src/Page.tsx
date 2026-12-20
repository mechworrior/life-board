import type { LibraryItemOut } from "@lifeboard/api-client";
import { LayoutGrid, Table2 } from "lucide-react";
import { useRef, useState } from "react";
import { useCollections, useItems } from "./api";
import { type DetailHandle, ItemDetail } from "./ItemDetail";
import { display, STATUS_LABEL, STATUSES } from "./lib";
import {
  CopyNote,
  Cover,
  inputCls,
  itemTitle,
  StatusChip,
  secondaryBtn,
  seriesText,
  UnsentChip,
  useDebounced,
} from "./ui";

type View = "table" | "grid";
const VIEW_KEY = "library.view";

function readView(): View {
  try {
    return localStorage.getItem(VIEW_KEY) === "grid" ? "grid" : "table";
  } catch {
    return "table";
  }
}

function writeView(view: View) {
  try {
    localStorage.setItem(VIEW_KEY, view);
  } catch {
    // storage unavailable: the choice just won't persist
  }
}

export default function Page() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [collection, setCollection] = useState("");
  const [series, setSeries] = useState("");
  const [view, setView] = useState<View>(readView);
  const [selected, setSelected] = useState<LibraryItemOut | null>(null);
  const detail = useRef<DetailHandle>(null);
  const q = useDebounced(search);
  const debouncedSeries = useDebounced(series);
  const items = useItems({
    q,
    status,
    collection_id: collection,
    series: debouncedSeries,
  });
  const collections = useCollections();

  function chooseView(v: View) {
    setView(v);
    writeView(v);
  }

  function open(item: LibraryItemOut) {
    if (item.id === selected?.id) return;
    if (detail.current && !detail.current.canLeave()) return;
    setSelected(item);
  }

  return (
    <section className="space-y-4">
      <h2 className="text-xl font-semibold">Library</h2>
      <div className="flex flex-wrap items-end gap-3">
        <input
          type="search"
          aria-label="Search"
          placeholder="Search"
          className={`${inputCls} max-w-xs`}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          aria-label="Status"
          className={`${inputCls} w-auto`}
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">All statuses</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {STATUS_LABEL[s]}
            </option>
          ))}
        </select>
        <select
          aria-label="Collection"
          className={`${inputCls} w-auto`}
          value={collection}
          onChange={(e) => setCollection(e.target.value)}
        >
          <option value="">All collections</option>
          {(collections.data ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <input
          aria-label="Series"
          placeholder="Series"
          className={`${inputCls} max-w-[12rem]`}
          value={series}
          onChange={(e) => setSeries(e.target.value)}
        />
        <div className="ml-auto flex gap-1">
          <button
            type="button"
            aria-label="Table view"
            aria-pressed={view === "table"}
            className={`${secondaryBtn} ${view === "table" ? "bg-neutral-100" : ""}`}
            onClick={() => chooseView("table")}
          >
            <Table2 size={16} />
          </button>
          <button
            type="button"
            aria-label="Cover grid view"
            aria-pressed={view === "grid"}
            className={`${secondaryBtn} ${view === "grid" ? "bg-neutral-100" : ""}`}
            onClick={() => chooseView("grid")}
          >
            <LayoutGrid size={16} />
          </button>
        </div>
      </div>

      <CopyNote offline={items.data?.offline} />
      {items.isPending && <p>Loading...</p>}
      {items.isError && <p role="alert">Could not load the library.</p>}
      {items.data && items.data.items.length === 0 && <p>No items found.</p>}
      {items.data && items.data.items.length > 0 && view === "table" && (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-neutral-500">
            <tr>
              <th className="py-1">Title</th>
              <th>Series</th>
              <th>Creators</th>
              <th>Status</th>
              <th>Location</th>
            </tr>
          </thead>
          <tbody>
            {items.data.items.map((item) => (
              <tr
                key={item.id}
                className="cursor-pointer border-t hover:bg-neutral-50"
                onClick={() => open(item)}
              >
                <td className="py-2">
                  <div>{itemTitle(item)}</div>
                  <div className="text-xs text-neutral-500">
                    {display(item, "subtitle").value}
                  </div>
                </td>
                <td>{seriesText(item)}</td>
                <td>{display(item, "creators").value}</td>
                <td>
                  <StatusChip status={item.status} /> <UnsentChip item={item} />
                </td>
                <td>{item.location}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {items.data && items.data.items.length > 0 && view === "grid" && (
        <ul className="grid grid-cols-3 gap-3 md:grid-cols-5 xl:grid-cols-7">
          {items.data.items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                className="block w-full text-left"
                aria-label={itemTitle(item)}
                onClick={() => open(item)}
              >
                <Cover item={item} />
                <UnsentChip item={item} />
              </button>
            </li>
          ))}
        </ul>
      )}

      {selected && (
        <div
          role="dialog"
          aria-label="Item details"
          className="fixed inset-y-0 right-0 z-40 w-full max-w-md overflow-y-auto border-l bg-background p-4 shadow-lg"
        >
          <ItemDetail
            key={selected.id}
            item={selected}
            onClose={() => setSelected(null)}
            ref={detail}
          />
        </div>
      )}
    </section>
  );
}
