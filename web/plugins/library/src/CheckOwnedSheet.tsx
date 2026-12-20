import { useState } from "react";
import { type CheckOwnedParams, isInvalidInput, useCheckOwned } from "./api";
import {
  BAD_CHECK_DIGIT,
  display,
  looksLikeIsbn,
  normalizeIsbn,
  VERDICT_LABEL,
} from "./lib";
import { inputCls, itemTitle, primaryBtn, StatusChip, seriesText } from "./ui";

export default function CheckOwnedSheet() {
  const [text, setText] = useState("");
  const [params, setParams] = useState<CheckOwnedParams | null>(null);
  const [badIsbn, setBadIsbn] = useState(false);
  const result = useCheckOwned(params);

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const value = text.trim();
    if (!value) return;
    const isbn = normalizeIsbn(value);
    setBadIsbn(!isbn && looksLikeIsbn(value));
    if (!isbn && looksLikeIsbn(value)) {
      setParams(null);
      return;
    }
    const next = isbn ? { isbn } : { title: value };
    // The same question has the same query key, so ask again by hand.
    if (params?.isbn === next.isbn && params?.title === next.title)
      void result.refetch();
    else setParams(next);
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
      {badIsbn && <p role="alert">{BAD_CHECK_DIGIT}</p>}
      {params && result.isError && (
        <p role="alert">
          {isInvalidInput(result.error)
            ? params.isbn
              ? BAD_CHECK_DIGIT
              : "Enter a title or ISBN to check."
            : "Could not check your library."}
        </p>
      )}
      {params && result.data && !result.isFetching && (
        <div className="space-y-2">
          <p role="status" className="text-lg font-semibold">
            {VERDICT_LABEL[result.data.verdict] ?? result.data.verdict}
          </p>
          {result.data.lookup_unavailable &&
            result.data.verdict === "not_found" && (
              <p className="text-sm">
                This ISBN couldn't be looked up just now, so another edition you
                own may have been missed. Check again later, or try the title.
              </p>
            )}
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
