import { useState } from "react";
import type { FieldSpec, Values } from "./collectible";
import { STATUS_LABEL } from "./lib";
import { inputCls } from "./ui";

// The inputs of a figure or goods form, one per field spec (collectible.ts).
export function CollectibleFields({
  main,
  more,
  values,
  onChange,
  prefix,
}: {
  main: FieldSpec[];
  more: FieldSpec[];
  values: Values;
  onChange: (key: string, value: string) => void;
  prefix: string;
}) {
  // Open from the start when a rarely used field already has a value (editing); then it stays
  // as the user leaves it.
  const [open, setOpen] = useState(() =>
    more.some((f) => (values[f.key] ?? "") !== ""),
  );
  const fields = (specs: FieldSpec[]) =>
    specs.map((f) => field(f, values, onChange, prefix));
  return (
    <>
      {fields(main)}
      <details
        open={open}
        onToggle={(e) => setOpen(e.currentTarget.open)}
        className="space-y-3 rounded-md border p-2"
      >
        <summary className="cursor-pointer text-sm font-medium">
          More details
        </summary>
        <div className="mt-3 space-y-3">{fields(more)}</div>
      </details>
    </>
  );
}

function field(
  f: FieldSpec,
  values: Values,
  onChange: (key: string, value: string) => void,
  prefix: string,
) {
  const id = `${prefix}-${f.key}`;
  const value = values[f.key] ?? "";
  if (f.type === "bool")
    return (
      <label
        key={f.key}
        htmlFor={id}
        className="flex items-center gap-2 text-sm"
      >
        <input
          id={id}
          type="checkbox"
          checked={value === "true"}
          onChange={(e) => onChange(f.key, e.target.checked ? "true" : "")}
        />
        {f.label}
      </label>
    );
  return (
    <label key={f.key} htmlFor={id} className="block space-y-1 text-sm">
      <span>{f.label}</span>
      {f.type === "select" ? (
        <select
          id={id}
          className={inputCls}
          value={value}
          onChange={(e) => onChange(f.key, e.target.value)}
        >
          {f.key !== "status" && <option value="" />}
          {f.options.map((o) => (
            <option key={o} value={o}>
              {STATUS_LABEL[o] ?? o}
            </option>
          ))}
        </select>
      ) : f.type === "textarea" || f.type === "lines" ? (
        <textarea
          id={id}
          className={inputCls}
          rows={f.type === "lines" ? 2 : 3}
          value={value}
          placeholder={f.hint ?? ""}
          onChange={(e) => onChange(f.key, e.target.value)}
        />
      ) : (
        <input
          id={id}
          className={inputCls}
          type={f.type === "date" ? "date" : "text"}
          inputMode={f.type === "int" ? "numeric" : undefined}
          value={value}
          placeholder={f.hint ?? ""}
          onChange={(e) => onChange(f.key, e.target.value)}
        />
      )}
    </label>
  );
}
