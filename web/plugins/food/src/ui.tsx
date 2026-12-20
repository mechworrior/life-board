import { FIRST_DAY, inputCls } from "@lifeboard/api-client";
import { SLOT_LABEL, SLOTS, type Slot } from "./lib";

// The fields of both forms.

export function KcalAndName({
  kcal,
  name,
  optional,
  onChange,
}: {
  kcal: string;
  name: string;
  optional?: boolean; // the name
  onChange: (change: { kcal?: string; name?: string }) => void;
}) {
  return (
    <div className="grid grid-cols-[6rem_minmax(0,1fr)] gap-3">
      <label className="block space-y-1 text-sm">
        <span>kcal</span>
        <input
          className={inputCls}
          inputMode="numeric"
          autoComplete="off"
          value={kcal}
          onChange={(e) => onChange({ kcal: e.target.value })}
        />
      </label>
      <label className="block space-y-1 text-sm">
        <span>{optional ? "Name (optional)" : "Name"}</span>
        <input
          className={inputCls}
          autoComplete="off"
          maxLength={200}
          value={name}
          onChange={(e) => onChange({ name: e.target.value })}
        />
      </label>
    </div>
  );
}

export function SlotAndDay({
  slot,
  day,
  last,
  onChange,
}: {
  slot: Slot;
  day: string;
  last: string;
  onChange: (change: { slot?: Slot; day?: string }) => void;
}) {
  return (
    <div className="grid grid-cols-2 gap-3">
      <label className="block space-y-1 text-sm">
        <span>Meal</span>
        <select
          className={inputCls}
          value={slot}
          onChange={(e) => onChange({ slot: e.target.value as Slot })}
        >
          {SLOTS.map((s) => (
            <option key={s} value={s}>
              {SLOT_LABEL[s]}
            </option>
          ))}
        </select>
      </label>
      <label className="block space-y-1 text-sm">
        <span>Day</span>
        <input
          type="date"
          className={inputCls}
          min={FIRST_DAY}
          max={last}
          value={day}
          onChange={(e) => onChange({ day: e.target.value })}
        />
      </label>
    </div>
  );
}
