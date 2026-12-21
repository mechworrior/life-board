import { lazy, Suspense, useState } from "react";
import {
  type CheckOwnedParams,
  dateProblem,
  useCheckOwned,
  useSaveItem,
} from "./api";
import { CollectibleFields } from "./CollectibleFields";
import {
  type Collectible,
  fieldGroups,
  newBody,
  type Values,
} from "./collectible";
import {
  BAD_JAN_CHECK_DIGIT,
  KIND_LABEL,
  looksLikeJan,
  normalizeJan,
  STATUSES,
} from "./lib";
import { CopyNote, inputCls, primaryBtn, StatusChip, secondaryBtn } from "./ui";

const BarcodeScanner = lazy(() => import("./BarcodeScanner"));

const DUPLICATE_TEXT: Record<string, string> = {
  owned: "You already own this.",
  lent: "This is lent out.",
  preordered: "This is already on order.",
  wishlist: "This is on your wishlist.",
  maybe: "Maybe you have this already: check the rows below.",
};

type Phase = "jan" | "review" | "saved";

const blank = (jan: string): Values => ({
  status: "owned",
  quantity: "1",
  jan,
});

// Adding a figure or goods item: its JAN (scanned or typed), then the fields of its kind.
export function AddCollectible({
  kind,
  header,
  initialJan,
  onBook,
}: {
  kind: Collectible;
  header: React.ReactNode;
  initialJan?: string;
  onBook: (isbn: string) => void; // a scan turned out to be a book's ISBN
}) {
  // One id per form: a retry after a lost response updates the same item.
  const [id, setId] = useState(() => crypto.randomUUID());
  const [phase, setPhase] = useState<Phase>(initialJan ? "review" : "jan");
  const [raw, setRaw] = useState("");
  const [scanning, setScanning] = useState(false);
  const [janError, setJanError] = useState("");
  const [values, setValues] = useState<Values>(blank(initialJan ?? ""));
  const [error, setError] = useState("");
  const [saved, setSaved] = useState({ title: "", queued: false });
  const save = useSaveItem();
  const jan = normalizeJan(values.jan ?? "");
  const question: CheckOwnedParams | null =
    phase === "review" && jan ? { jan, kind } : null;
  const owned = useCheckOwned(question);
  const verdict = owned.data?.verdict;

  function takeJan(value: string) {
    const n = normalizeJan(value);
    if (n === null) {
      setJanError(
        looksLikeJan(value)
          ? BAD_JAN_CHECK_DIGIT
          : "Enter the 8 or 13 digit JAN barcode number.",
      );
      return;
    }
    setJanError("");
    setValues({ ...values, jan: n });
    setPhase("review");
  }

  function reset() {
    setId(crypto.randomUUID());
    setPhase("jan");
    setRaw("");
    setValues(blank(""));
    setError("");
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const made = newBody(kind, values, new Date().toISOString());
    if ("error" in made) {
      setError(made.error);
      return;
    }
    setError("");
    const label = made.body.title ?? "";
    save.mutate(
      { id, body: made.body, label },
      {
        onSuccess: (result) => {
          setSaved({ title: label, queued: "queued" in result });
          setPhase("saved");
        },
      },
    );
  }

  if (phase === "saved")
    return (
      <div className="space-y-3">
        <p role="status" className="text-base">
          {saved.queued ? "Saved on this device" : "Saved"}: {saved.title}
        </p>
        {saved.queued && (
          <p className="text-sm">
            The server can't be reached. It will be sent when there is a
            connection.
          </p>
        )}
        <button type="button" className={primaryBtn} onClick={reset}>
          Add another
        </button>
      </div>
    );

  if (phase === "jan" && scanning)
    return (
      <Suspense fallback={<p>Loading scanner...</p>}>
        <BarcodeScanner
          any
          onDetected={(code, hit) => {
            if (hit?.kind === "isbn") onBook(code);
            else takeJan(code);
          }}
          onClose={() => setScanning(false)}
        />
      </Suspense>
    );

  if (phase === "jan")
    return (
      <div className="space-y-3">
        {header}
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            takeJan(raw);
          }}
        >
          <label className="block space-y-1 text-sm">
            <span>JAN</span>
            <input
              className={inputCls}
              inputMode="numeric"
              value={raw}
              onChange={(e) => setRaw(e.target.value)}
            />
          </label>
          {janError && (
            <p role="alert" className="text-sm text-red-700">
              {janError}
            </p>
          )}
          <div className="flex items-center gap-4">
            <button type="submit" className={primaryBtn}>
              Continue
            </button>
            <button
              type="button"
              className={secondaryBtn}
              onClick={() => setScanning(true)}
            >
              Scan
            </button>
            <button
              type="button"
              className="text-sm underline"
              onClick={() => setPhase("review")}
            >
              No JAN
            </button>
          </div>
        </form>
      </div>
    );

  const groups = fieldGroups(kind, values.status, STATUSES, ["lent_to"]);
  return (
    <form className="space-y-3" onSubmit={submit}>
      <p className="text-xs text-neutral-500">
        {KIND_LABEL[kind]}
        {jan ? ` · JAN ${jan}` : " · no JAN"}
      </p>
      {verdict && verdict !== "not_found" && (
        <div
          role="alert"
          className="space-y-1 rounded-md border border-amber-500 p-2 text-sm"
        >
          <p>{DUPLICATE_TEXT[verdict]}</p>
          <ul className="text-xs">
            {owned.data?.items.map((i) => (
              <li key={i.id}>
                {[i.title, i.edition, i.release].filter(Boolean).join(" · ")}{" "}
                <StatusChip status={i.status} />
              </li>
            ))}
          </ul>
        </div>
      )}
      <CopyNote offline={owned.data?.offline} />
      {owned.isError && (
        <p role="alert" className="text-sm">
          Couldn't check for duplicates.
        </p>
      )}
      <CollectibleFields
        main={groups.main}
        more={groups.more}
        values={values}
        onChange={(key, value) => setValues({ ...values, [key]: value })}
        prefix="add"
      />
      {error && (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      )}
      {save.isError && (
        <p role="alert" className="text-sm text-red-700">
          Could not save. Try again.
          {dateProblem(save.error) && ` ${dateProblem(save.error)}`}
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" className={primaryBtn} disabled={save.isPending}>
          Save
        </button>
        <button
          type="button"
          className={secondaryBtn}
          disabled={save.isPending}
          onClick={reset}
        >
          Start over
        </button>
      </div>
    </form>
  );
}
