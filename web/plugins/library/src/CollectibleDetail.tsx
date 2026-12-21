import type { LibraryItemOut } from "@lifeboard/api-client";
import { isUnreachable } from "@lifeboard/api-client";
import { type Ref, useImperativeHandle, useState } from "react";
import { useEditItem, useItem, useSplitItem } from "./api";
import { CollectibleFields } from "./CollectibleFields";
import {
  type Collectible,
  changesOf,
  fieldGroups,
  type Values,
  valuesOf,
} from "./collectible";
import { KIND_LABEL, STATUSES } from "./lib";
import { type DetailHandle, itemTitle, primaryBtn, secondaryBtn } from "./ui";

const sameValue = (a: string, b: string) => a === b;

// The edits that differ from the given values.
const pickChanged = (edits: Values, from: Values): Values =>
  Object.fromEntries(
    Object.entries(edits).filter(([k, v]) => !sameValue(v, from[k] ?? "")),
  );

// Detail and edit form of a figure or goods item, for the desktop drawer and the mobile panel.
export function CollectibleDetail({
  item: known,
  onClose,
  ref,
}: {
  item: LibraryItemOut;
  onClose: () => void;
  ref?: Ref<DetailHandle>;
}) {
  const item = useItem(known);
  const kind = item.kind as Collectible;
  const save = useEditItem(item.id);
  const split = useSplitItem(item.id);
  // Only what the user changed; every other field follows the item.
  const [edits, setEdits] = useState<Values>({});
  const [result, setResult] = useState<
    "saved" | "kept" | "queued" | "split" | null
  >(null);
  const [problem, setProblem] = useState("");
  const stored = valuesOf(item);
  const values: Values = { ...stored, ...edits };
  const dirty = Object.keys(pickChanged(edits, stored)).length > 0;
  const deleted = item.deleted_at !== null && !save.isPending;
  const busy = save.isPending || split.isPending;
  const groups = fieldGroups(kind, values.status, STATUSES);

  function edit(key: string, value: string) {
    const next = { ...edits, [key]: value };
    setEdits(save.isPending ? next : pickChanged(next, stored));
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    setResult(null);
    const checked = changesOf(kind, edits, item);
    if ("error" in checked) {
      setProblem(checked.error);
      return;
    }
    setProblem("");
    save.mutate((fresh) => changesOf(kind, edits, fresh) as object, {
      onSuccess: ({ row, outcome }) => {
        if (outcome === "deleted") return;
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

  function splitOne() {
    setResult(null);
    split.mutate(undefined, { onSuccess: () => setResult("split") });
  }

  const canLeave = () =>
    !busy &&
    (!dirty || deleted || window.confirm("Discard your unsaved changes?"));
  useImperativeHandle(ref, () => ({ canLeave }));

  const quantity = item.quantity ?? 1;
  return (
    <form className="space-y-3" onSubmit={submit}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="break-words text-lg font-semibold">
            {itemTitle(item)}
          </h3>
          <p className="text-xs text-neutral-500">{KIND_LABEL[kind]}</p>
        </div>
        <button
          type="button"
          className={`${secondaryBtn} shrink-0`}
          disabled={busy}
          onClick={() => canLeave() && onClose()}
        >
          Back
        </button>
      </div>
      <CollectibleFields
        key={item.id}
        main={groups.main}
        more={groups.more}
        values={values}
        onChange={edit}
        prefix="item"
      />
      {quantity > 1 && (
        <div className="space-y-1 rounded-md border p-2 text-sm">
          <p>
            This row holds {quantity} copies. To lend, sell or move one, split
            it off into its own row.
          </p>
          <button
            type="button"
            className={secondaryBtn}
            disabled={busy || dirty || deleted}
            onClick={splitOne}
          >
            Split one copy off
          </button>
          {dirty && (
            <p className="text-xs text-neutral-500">Save your changes first.</p>
          )}
        </div>
      )}
      {(save.isError || split.isError) && (
        <p role="alert" className="text-sm text-red-700">
          Could not save. Try again.
          {isUnreachable(save.error ?? split.error) &&
            " A change to an item that is already on the server needs a connection."}
        </p>
      )}
      {problem && (
        <p role="alert" className="text-sm text-red-700">
          {problem}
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
      {busy && <p>Saving...</p>}
      {result === "saved" && !dirty && <p role="status">Saved</p>}
      {result === "split" && <p role="status">One copy now has its own row.</p>}
      {result === "queued" && !dirty && (
        <p role="status">
          Saved on this device; it will be sent when there is a connection.
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" className={primaryBtn} disabled={busy || deleted}>
          Save
        </button>
        <button
          type="button"
          className={`${secondaryBtn} text-red-700`}
          disabled={busy || deleted}
          onClick={remove}
        >
          Delete
        </button>
      </div>
    </form>
  );
}
