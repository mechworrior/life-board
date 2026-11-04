import type { LibraryItemOut } from "@lifeboard/api-client";
import { useState } from "react";
import { useCollections, useSaveItem } from "./api";
import {
  creatorsText,
  type DisplayField,
  display,
  orNull,
  parseCreators,
  STATUS_LABEL,
  STATUSES,
  type Status,
  toInput,
} from "./lib";
import { inputCls, itemTitle, primaryBtn, secondaryBtn } from "./ui";

const TEXT_FIELDS: { field: DisplayField; label: string }[] = [
  { field: "title", label: "Title" },
  { field: "subtitle", label: "Subtitle" },
  { field: "title_yomi", label: "Title reading" },
  { field: "series", label: "Series" },
  { field: "series_index", label: "Volume" },
  { field: "edition", label: "Edition" },
  { field: "creators", label: "Creators" },
];

function myValue(item: LibraryItemOut, field: DisplayField): string {
  return field === "creators"
    ? creatorsText(item.creators)
    : (item[field] ?? "");
}

// Detail + edit form shared by the desktop drawer and the mobile panel.
export function ItemDetail({
  item,
  onClose,
  onSaved,
}: {
  item: LibraryItemOut;
  onClose: () => void;
  onSaved: (item: LibraryItemOut) => void;
}) {
  const save = useSaveItem();
  const collections = useCollections();
  const [text, setText] = useState(() =>
    Object.fromEntries(
      TEXT_FIELDS.map(({ field }) => [field, myValue(item, field)]),
    ),
  );
  const [status, setStatus] = useState(item.status);
  const [location, setLocation] = useState(item.location ?? "");
  const [lentTo, setLentTo] = useState(item.lent_to ?? "");
  const [notes, setNotes] = useState(item.notes ?? "");
  const [collectionIds, setCollectionIds] = useState(item.collection_ids);
  const [saved, setSaved] = useState(false);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaved(false);
    const mine = (f: DisplayField) => orNull(text[f] ?? "");
    const creators =
      text.creators === myValue(item, "creators")
        ? item.creators // unchanged: keep readings and roles
        : parseCreators(text.creators ?? "");
    save.mutate(
      {
        id: item.id,
        body: toInput(item, {
          title: mine("title"),
          subtitle: mine("subtitle"),
          title_yomi: mine("title_yomi"),
          series: mine("series"),
          series_index: mine("series_index"),
          edition: mine("edition"),
          creators,
          status: status as Status,
          location: orNull(location),
          lent_to: orNull(lentTo),
          notes: orNull(notes),
          collection_ids: collectionIds,
        }),
      },
      {
        onSuccess: (out) => {
          setSaved(true);
          onSaved(out);
        },
      },
    );
  }

  function remove() {
    if (!window.confirm(`Delete "${itemTitle(item)}"?`)) return;
    save.mutate(
      {
        id: item.id,
        body: toInput(item, { deleted_at: new Date().toISOString() }),
      },
      { onSuccess: onClose },
    );
  }

  return (
    <form className="space-y-3" onSubmit={submit}>
      <div className="flex items-start justify-between gap-2">
        <h3 className="text-lg font-semibold">{itemTitle(item)}</h3>
        <button type="button" className={secondaryBtn} onClick={onClose}>
          Back
        </button>
      </div>
      {item.metadata_pending && (
        <p className="text-sm text-neutral-500">
          Details pending (NDL has no record yet)
        </p>
      )}
      {item.isbn13 && (
        <p className="text-xs text-neutral-500">ISBN {item.isbn13}</p>
      )}
      {TEXT_FIELDS.map(({ field, label }) => {
        const shown = display(item, field);
        const looked = !text[field] && shown.fromLookup;
        return (
          <label key={field} className="block space-y-1 text-sm">
            <span className="flex items-center gap-2">
              {label}
              {looked && (
                <span className="text-xs text-neutral-500">from NDL</span>
              )}
            </span>
            <input
              className={`${inputCls} ${looked ? "placeholder:text-neutral-500 placeholder:italic" : ""}`}
              value={text[field] ?? ""}
              placeholder={looked ? shown.value : ""}
              onChange={(e) => setText({ ...text, [field]: e.target.value })}
            />
          </label>
        );
      })}
      <label className="block space-y-1 text-sm">
        <span>Status</span>
        <select
          className={inputCls}
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {STATUS_LABEL[s]}
            </option>
          ))}
        </select>
      </label>
      <label className="block space-y-1 text-sm">
        <span>Location</span>
        <input
          className={inputCls}
          value={location}
          onChange={(e) => setLocation(e.target.value)}
        />
      </label>
      <label className="block space-y-1 text-sm">
        <span>Lent to</span>
        <input
          className={inputCls}
          value={lentTo}
          onChange={(e) => setLentTo(e.target.value)}
        />
      </label>
      <label className="block space-y-1 text-sm">
        <span>Notes</span>
        <textarea
          className={inputCls}
          rows={3}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
      </label>
      {(collections.data ?? []).length > 0 && (
        <fieldset className="space-y-1 text-sm">
          <legend>Collections</legend>
          {(collections.data ?? []).map((c) => (
            <label key={c.id} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={collectionIds.includes(c.id)}
                onChange={(e) =>
                  setCollectionIds(
                    e.target.checked
                      ? [...collectionIds, c.id]
                      : collectionIds.filter((id) => id !== c.id),
                  )
                }
              />
              {c.name}
            </label>
          ))}
        </fieldset>
      )}
      {save.isError && (
        <p role="alert" className="text-sm text-red-700">
          Could not save. Try again.
        </p>
      )}
      {saved && <p role="status">Saved</p>}
      <div className="flex gap-2">
        <button type="submit" className={primaryBtn} disabled={save.isPending}>
          Save
        </button>
        <button
          type="button"
          className={`${secondaryBtn} text-red-700`}
          disabled={save.isPending}
          onClick={remove}
        >
          Delete
        </button>
      </div>
    </form>
  );
}
