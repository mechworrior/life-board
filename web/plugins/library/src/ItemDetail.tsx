import type { LibraryItemIn, LibraryItemOut } from "@lifeboard/api-client";
import { isUnreachable } from "@lifeboard/api-client";
import { type Ref, useImperativeHandle, useState } from "react";
import { dateProblem, useCollections, useEditItem, useItem } from "./api";
import { CollectibleDetail } from "./CollectibleDetail";
import {
  creatorsText,
  type DisplayField,
  display,
  isBook,
  lookedUpCreators,
  orNull,
  parseCreators,
  STATUS_LABEL,
  STATUSES,
  type Status,
} from "./lib";
import type { LocalItem } from "./offline";
import { PhotoStrip } from "./PhotoStrip";
import {
  type DetailHandle,
  inputCls,
  itemTitle,
  primaryBtn,
  secondaryBtn,
} from "./ui";

export type { DetailHandle };

const TEXT_FIELDS: { field: DisplayField; label: string }[] = [
  { field: "title", label: "Title" },
  { field: "subtitle", label: "Subtitle" },
  { field: "title_yomi", label: "Title reading" },
  { field: "series", label: "Series" },
  { field: "series_index", label: "Volume" },
  { field: "edition", label: "Edition" },
  { field: "creators", label: "Creators" },
];

type Values = Record<
  DisplayField | "status" | "location" | "lent_to" | "notes",
  string
> & { collection_ids: string[] };
type Edits = Partial<Values>;

// What the form shows for an item nobody is editing.
function valuesOf(item: LibraryItemOut): Values {
  return {
    title: item.title ?? "",
    subtitle: item.subtitle ?? "",
    title_yomi: item.title_yomi ?? "",
    series: item.series ?? "",
    series_index: item.series_index ?? "",
    edition: item.edition ?? "",
    creators: creatorsText(item.creators),
    status: item.status,
    location: item.location ?? "",
    lent_to: item.lent_to ?? "",
    notes: item.notes ?? "",
    collection_ids: item.collection_ids,
  };
}

const sameValue = (a: unknown, b: unknown) =>
  Array.isArray(a) && Array.isArray(b)
    ? String([...a].sort()) === String([...b].sort())
    : a === b;

// The edits that differ from the given values.
const pickChanged = (edits: Edits, from: Edits): Edits =>
  Object.fromEntries(
    Object.entries(edits).filter(
      ([k, v]) => !sameValue(v, from[k as keyof Values]),
    ),
  );

// The edited fields, as the API takes them.
function changesOf(edits: Edits, fresh: LibraryItemOut) {
  const { creators, status, collection_ids, ...texts } = edits;
  const changes: Partial<LibraryItemIn> = Object.fromEntries(
    Object.entries(texts).map(([k, v]) => [k, orNull(v)]),
  );
  if (creators !== undefined)
    changes.creators = parseCreators(creators, fresh.creators);
  if (status !== undefined) changes.status = status as Status;
  if (collection_ids) changes.collection_ids = collection_ids;
  return changes;
}

interface DetailProps {
  item: LibraryItemOut;
  onClose: () => void;
  ref?: Ref<DetailHandle>;
}

// Detail + edit form shared by the desktop drawer and the mobile panel: the book form for a
// book, the figure and goods form for those (a figure never opens in the book form).
export function ItemDetail(props: DetailProps) {
  return isBook(props.item) ? (
    <BookDetail {...props} />
  ) : (
    <CollectibleDetail {...props} />
  );
}

function BookDetail({
  item: known,
  onClose,
  ref,
}: {
  item: LibraryItemOut;
  onClose: () => void;
  ref?: Ref<DetailHandle>;
}) {
  const item = useItem(known);
  const save = useEditItem(item.id);
  const collections = useCollections();
  // Only what the user changed; every other field follows the item.
  const [edits, setEdits] = useState<Edits>({});
  const [result, setResult] = useState<"saved" | "kept" | "queued" | null>(
    null,
  );
  const stored = valuesOf(item);
  const values: Values = { ...stored, ...edits };
  const dirty = Object.keys(pickChanged(edits, stored)).length > 0;
  const deleted = item.deleted_at !== null && !save.isPending;

  function edit(change: Edits) {
    const next = { ...edits, ...change };
    // While a save runs, a value typed back is still a change to what it sends.
    setEdits(save.isPending ? next : pickChanged(next, stored));
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    setResult(null);
    save.mutate((fresh) => changesOf(edits, fresh), {
      onSuccess: ({ row, outcome }) => {
        if (outcome === "deleted") return;
        // Keep only what was typed since, whether ours or a newer row won.
        setEdits((now) => pickChanged(pickChanged(now, edits), valuesOf(row)));
        setResult(outcome);
      },
    });
  }

  function remove() {
    if (!window.confirm(`Delete "${itemTitle(item)}"?`)) return;
    setResult(null);
    save.mutate(() => ({ deleted_at: new Date().toISOString() }), {
      onSuccess: ({ outcome }) => {
        if (outcome === "kept") setResult(outcome);
        else onClose();
      },
    });
  }

  const canLeave = () =>
    !save.isPending &&
    (!dirty || deleted || window.confirm("Discard your unsaved changes?"));
  useImperativeHandle(ref, () => ({ canLeave }));

  return (
    <form className="space-y-3" onSubmit={submit}>
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 break-words text-lg font-semibold">
          {itemTitle(item)}
        </h3>
        <button
          type="button"
          className={`${secondaryBtn} shrink-0`}
          disabled={save.isPending}
          onClick={() => canLeave() && onClose()}
        >
          Back
        </button>
      </div>
      <PhotoStrip item={item} unsent={Boolean((known as LocalItem).unsent)} />
      {item.metadata_pending && (
        <p className="text-sm text-neutral-500">
          Details pending (NDL has not answered yet)
        </p>
      )}
      {item.metadata_source === "ndl" && !item.metadata && (
        <p className="text-sm text-neutral-500">
          Not found, fill in by hand. NDL has no record of this ISBN.
        </p>
      )}
      {item.isbn13 && (
        <p className="text-xs text-neutral-500">ISBN {item.isbn13}</p>
      )}
      {TEXT_FIELDS.map(({ field, label }) => {
        const shown = display(item, field);
        const looked = !values[field] && shown.fromLookup;
        const cls = `${inputCls} ${looked ? "placeholder:text-neutral-500 placeholder:italic" : ""}`;
        const onChange = (
          e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
        ) => edit({ [field]: e.target.value });
        return (
          <label
            key={field}
            htmlFor={`item-${field}`}
            className="block space-y-1 text-sm"
          >
            <span className="flex items-center gap-2">
              {label}
              {looked && (
                <span className="text-xs text-neutral-500">from NDL</span>
              )}
            </span>
            {field === "creators" ? (
              <textarea
                id="item-creators"
                className={cls}
                rows={3}
                value={values[field]}
                placeholder={looked ? lookedUpCreators(item).join("\n") : ""}
                onChange={onChange}
              />
            ) : (
              <input
                id={`item-${field}`}
                className={cls}
                value={values[field]}
                placeholder={looked ? shown.value : ""}
                onChange={onChange}
              />
            )}
          </label>
        );
      })}
      <label className="block space-y-1 text-sm">
        <span>Status</span>
        <select
          className={inputCls}
          value={values.status}
          onChange={(e) => edit({ status: e.target.value })}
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
          value={values.location}
          onChange={(e) => edit({ location: e.target.value })}
        />
      </label>
      <label className="block space-y-1 text-sm">
        <span>Lent to</span>
        <input
          className={inputCls}
          value={values.lent_to}
          onChange={(e) => edit({ lent_to: e.target.value })}
        />
      </label>
      <label className="block space-y-1 text-sm">
        <span>Notes</span>
        <textarea
          className={inputCls}
          rows={3}
          value={values.notes}
          onChange={(e) => edit({ notes: e.target.value })}
        />
      </label>
      {(collections.data ?? []).length > 0 && (
        <fieldset className="space-y-1 text-sm">
          <legend>Collections</legend>
          {(collections.data ?? []).map((c) => (
            <label key={c.id} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={values.collection_ids.includes(c.id)}
                onChange={(e) =>
                  edit({
                    collection_ids: e.target.checked
                      ? [...values.collection_ids, c.id]
                      : values.collection_ids.filter((id) => id !== c.id),
                  })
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
          {dateProblem(save.error) && ` ${dateProblem(save.error)}`}
          {isUnreachable(save.error) &&
            " A change to a book that is already on the server needs a connection."}
        </p>
      )}
      {deleted && (
        <p role="alert" className="text-sm text-red-700">
          This item has been deleted, so changes can't be saved.
        </p>
      )}
      {result === "kept" && (
        <p role="alert" className="text-sm text-red-700">
          A newer change from another device was kept; your edit was not saved.
        </p>
      )}
      {save.isPending && <p>Saving...</p>}
      {result === "saved" && !dirty && <p role="status">Saved</p>}
      {result === "queued" && !dirty && (
        <p role="status">
          Saved on this device; it will be sent when there is a connection.
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="submit"
          className={primaryBtn}
          disabled={save.isPending || deleted}
        >
          Save
        </button>
        <button
          type="button"
          className={`${secondaryBtn} text-red-700`}
          disabled={save.isPending || deleted}
          onClick={remove}
        >
          Delete
        </button>
      </div>
    </form>
  );
}
