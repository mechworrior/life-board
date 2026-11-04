import { useState } from "react";
import { type CheckOwnedParams, useCheckOwned } from "./api";
import { display, normalizeIsbn, VERDICT_LABEL } from "./lib";
import { inputCls, itemTitle, primaryBtn, StatusChip, seriesText } from "./ui";

export default function CheckOwnedSheet() {
  const [text, setText] = useState("");
  const [params, setParams] = useState<CheckOwnedParams | null>(null);
  const result = useCheckOwned(params);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const value = text.trim();
    if (!value) return;
    const isbn = normalizeIsbn(value);
    setParams(isbn ? { isbn } : { title: value });
  }

  return (
    <div className="space-y-3">
      <form className="space-y-3" onSubmit={submit}>
        <label className="block space-y-1 text-sm">
          <span>ISBN or title</span>
          <input
            className={inputCls}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        <button type="submit" className={primaryBtn}>
          Check
        </button>
      </form>
      {params && result.isFetching && <p>Checking...</p>}
      {params && result.isError && (
        <p role="alert">Could not check your library.</p>
      )}
      {params && result.data && !result.isFetching && (
        <div className="space-y-2">
          <p role="status" className="text-lg font-semibold">
            {VERDICT_LABEL[result.data.verdict] ?? result.data.verdict}
          </p>
          <ul className="divide-y text-sm">
            {result.data.items.map((item) => (
              <li
                key={item.id}
                className="flex items-center justify-between gap-2 py-2"
              >
                <span>
                  <span className="block">{itemTitle(item)}</span>
                  <span className="block text-xs text-neutral-500">
                    {[seriesText(item), display(item, "edition").value]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                </span>
                <StatusChip status={item.status} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
