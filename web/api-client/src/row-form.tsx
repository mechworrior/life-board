// A row in a list, which opens into a form to correct or delete it.
import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { isUnreachable } from "./client";
import type { EditResult } from "./rows";
import { Problem, primaryBtn, secondaryBtn, useFocusOnMount } from "./ui";

const NEEDS_CONNECTION =
  "This is already on the server. Changing it needs a connection.";

/** Corrects or deletes a row. `save` is a mutation around editRow. */
export function EditForm<Fields extends { deleted_at: string | null }>({
  row,
  title,
  save,
  locked,
  read,
  close,
  children,
}: {
  row: Fields;
  title: string;
  save: {
    isPending: boolean;
    mutate(
      changes: Partial<Fields>,
      then: {
        onSuccess: (result: EditResult<unknown>) => void;
        onError: (error: Error) => void;
      },
    ): void;
  };
  locked: boolean; // the server has it and can't be reached
  read: () => Partial<Fields> | string; // what the form holds, or what is wrong with it
  close: () => void;
  children: ReactNode;
}) {
  const [error, setError] = useState("");
  const ref = useFocusOnMount<HTMLFormElement>();

  function change(changes: Partial<Fields>) {
    setError("");
    save.mutate(changes, {
      onSuccess: ({ outcome }) => {
        if (outcome !== "kept") return close();
        setError("Another device changed it just now. Look again, then save.");
      },
      onError: (e) =>
        setError(
          isUnreachable(e) ? NEEDS_CONNECTION : "Could not save. Try again.",
        ),
    });
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (save.isPending) return;
    const values = read();
    if (typeof values === "string") return setError(values);
    // Only what was changed here, so another device's edits of the rest stay.
    const changed = Object.entries(values).filter(
      ([key, value]) => value !== row[key as keyof Fields],
    );
    if (changed.length === 0) return close();
    change(Object.fromEntries(changed) as Partial<Fields>);
  }

  function remove() {
    if (save.isPending || !window.confirm(`Delete "${title}"?`)) return;
    change({ deleted_at: new Date().toISOString() } as Partial<Fields>);
  }

  return (
    <form
      ref={ref}
      tabIndex={-1}
      aria-label={`Change ${title}`}
      className="space-y-3 p-3 outline-none"
      onSubmit={submit}
      noValidate
    >
      <fieldset disabled={locked} className="min-w-0 space-y-3">
        {children}
      </fieldset>
      {locked && <p className="text-sm">{NEEDS_CONNECTION}</p>}
      {error && <Problem>{error}</Problem>}
      <div className="flex flex-wrap gap-2">
        {!locked && (
          <>
            <button
              type="submit"
              className={primaryBtn}
              aria-disabled={save.isPending}
            >
              Save
            </button>
            <button
              type="button"
              className={secondaryBtn}
              aria-disabled={save.isPending}
              onClick={remove}
            >
              Delete
            </button>
          </>
        )}
        <button
          type="button"
          className={secondaryBtn}
          aria-disabled={save.isPending}
          onClick={() => save.isPending || close()}
        >
          Back
        </button>
      </div>
    </form>
  );
}

/** A row in a list, which opens into a form. */
export function RowItem({
  children,
  form,
}: {
  children: ReactNode;
  form: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const wasOpen = useRef(false);
  const item = useRef<HTMLLIElement>(null);
  const isOpen = useRef(open);
  isOpen.current = open;
  // A row that leaves the list takes the focus with it: give that to the section's heading, or
  // to the button that opens the section.
  useLayoutEffect(() => {
    const li = item.current;
    const heading = li
      ?.closest("section")
      ?.querySelector<HTMLElement>("h3, button[aria-expanded]");
    return () => {
      const { activeElement, body } = document;
      // A click does not focus a button in every browser; then the body has it.
      if (
        li?.contains(activeElement) ||
        (isOpen.current && activeElement === body)
      )
        heading?.focus();
    };
  }, []);
  const close = () => {
    wasOpen.current = true;
    setOpen(false);
  };
  if (open) return <li ref={item}>{form(close)}</li>;
  return (
    <li ref={item}>
      <button
        type="button"
        // Takes the focus back after the form.
        ref={(button) => {
          if (!button || !wasOpen.current) return;
          wasOpen.current = false;
          button.focus();
        }}
        className="flex w-full items-center gap-3 p-3 text-left text-sm hover:bg-accent"
        onClick={() => setOpen(true)}
      >
        {children}
      </button>
    </li>
  );
}
