import {
  ApiError,
  isUnreachable,
  type LibraryItemOut,
  type PhotoOut,
} from "@lifeboard/api-client";
import { useEffect, useRef, useState } from "react";
import type { LocalItem } from "./offline";
import {
  photoProblem,
  useDeletePhoto,
  useFirstPhoto,
  useMakeFirst,
  usePhotosOf,
  useUploadPhoto,
} from "./photo-api";
import {
  queuePhoto,
  removeWaitingPhoto,
  useItemUnsent,
  useWaitingPhotos,
  type WaitingPhoto,
} from "./photo-queue";
import { PHOTOS_PER_ITEM, resizePhoto } from "./photos";
import { itemTitle, secondaryBtn } from "./ui";

// A phone has a camera to open straight from the form; a desktop only has a file chooser.
const hasCamera = () =>
  typeof window.matchMedia === "function" &&
  window.matchMedia("(pointer: coarse)").matches;

// Whether a failed upload is worth keeping: no answer, or the server broke (any 5xx).
const canWait = (error: unknown) =>
  isUnreachable(error) || (error instanceof ApiError && error.status >= 500);

// The photos of one item: a strip of thumbnails, a viewer on tap, and buttons to add. A photo
// that cannot be sent now (no connection, or its item has not reached the server) is kept on the
// device and shown as waiting; the shell's sync sends it (photo-queue.ts).
export function PhotoStrip({
  item,
  unsent: first,
}: {
  item: LibraryItemOut;
  // What the list knew when the item was opened; the queue is read again for the rest.
  unsent?: LocalItem["unsent"];
}) {
  // The item is still on this device only (the server has no row yet): photos wait for it.
  const unsent = useItemUnsent(item.id, first);
  const photos = usePhotosOf(item.id);
  const waiting = useWaitingPhotos(item.id);
  const upload = useUploadPhoto(item.id);
  const [problem, setProblem] = useState("");
  // The photos this strip put on the device; the notice counts those that still wait.
  const [kept, setKept] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null); // the thumbnail to give focus back to
  const files = useRef<HTMLInputElement>(null);
  const camera = useRef<HTMLInputElement>(null);
  const deleted = item.deleted_at !== null;
  // A refused photo is not counted: the server did not take a place for it.
  const counted = photos.length + waiting.filter((w) => !w.error).length;
  const full = counted >= PHOTOS_PER_ITEM;
  const blocked =
    unsent === "refused"
      ? "This item was not saved. Fix or discard it on the Sync screen before adding photos."
      : deleted
        ? "Photos cannot be added to a deleted item."
        : full
          ? `An item holds at most ${PHOTOS_PER_ITEM} photos.`
          : "";

  async function add(chosen: FileList | null) {
    if (!chosen || chosen.length === 0) return;
    setProblem("");
    setKept([]);
    setBusy(true);
    const room = Math.max(0, PHOTOS_PER_ITEM - counted);
    const take = [...chosen].slice(0, room);
    const left = chosen.length - take.length;
    let added = 0;
    const queued: string[] = [];
    const title = itemTitle(item);
    try {
      for (const file of take) {
        const small = await resizePhoto(file);
        const id = crypto.randomUUID(); // the same id on every try: the server adds it once
        if (unsent) {
          await queuePhoto(item.id, title, small, id);
          queued.push(id);
          continue;
        }
        try {
          await upload.mutateAsync({ id, photo: small });
          added += 1;
        } catch (error) {
          if (!canWait(error)) throw error;
          await queuePhoto(item.id, title, small, id);
          queued.push(id);
        }
      }
      setKept(queued);
      if (left > 0)
        setProblem(
          `Only ${take.length} more ${take.length === 1 ? "photo fits" : "photos fit"}; ${left} ${left === 1 ? "was" : "were"} not added.`,
        );
    } catch (error) {
      const base = photoProblem(error);
      setKept(queued); // those before the failure are on the device all the same
      const done = added + queued.length;
      setProblem(
        done > 0
          ? `${base} ${done} ${done === 1 ? "photo was" : "photos were"} added before it failed.`
          : base,
      );
    } finally {
      setBusy(false);
      for (const input of [files.current, camera.current])
        if (input) input.value = ""; // the same file can be chosen again
    }
  }

  const title = itemTitle(item);
  // Of the photos put on the device just now, those that still wait (not sent, not refused).
  const stillWaiting = waiting.filter((w) => !w.error && kept.includes(w.id));
  return (
    <section className="space-y-2" aria-label="Photos">
      <p className="text-sm font-medium">Photos</p>
      {photos.length + waiting.length > 0 && (
        <ul className="flex gap-2 overflow-x-auto pb-1">
          {photos.map((p, i) => (
            <li key={p.id} className="shrink-0">
              <button
                type="button"
                aria-label={`View photo ${i + 1} of ${photos.length}`}
                onClick={(e) => {
                  opener.current = e.currentTarget;
                  setViewing(p.id);
                }}
              >
                <img
                  src={p.url}
                  alt={`${title} (${i + 1} of ${photos.length})`}
                  width={64}
                  height={64}
                  loading="lazy"
                  className="size-16 rounded-md border object-cover"
                />
              </button>
            </li>
          ))}
          {waiting.map((w, i) => (
            <WaitingThumb
              key={w.id}
              photo={w}
              title={title}
              number={photos.length + i + 1}
            />
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={secondaryBtn}
          disabled={busy || blocked !== ""}
          onClick={() => files.current?.click()}
        >
          Add photo
        </button>
        {hasCamera() && (
          <button
            type="button"
            className={secondaryBtn}
            disabled={busy || blocked !== ""}
            onClick={() => camera.current?.click()}
          >
            Take photo
          </button>
        )}
        <input
          ref={files}
          type="file"
          accept="image/*"
          multiple
          hidden
          aria-label="Choose photos"
          data-testid="photo-input"
          onChange={(e) => void add(e.target.files)}
        />
        <input
          ref={camera}
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          aria-label="Take a photo"
          onChange={(e) => void add(e.target.files)}
        />
      </div>
      {busy && <p role="status">Sending the photo...</p>}
      {unsent && unsent !== "refused" && (
        <p className="text-xs text-neutral-500">
          This item has not reached the server yet. Its photos are sent after
          it.
        </p>
      )}
      {blocked && <p className="text-xs text-neutral-500">{blocked}</p>}
      {stillWaiting.length > 0 && (
        <p role="status">
          {stillWaiting.length}{" "}
          {stillWaiting.length === 1 ? "photo is" : "photos are"} kept on this
          device and will be sent when you are online.
        </p>
      )}
      {problem && (
        <p role="alert" className="text-sm text-red-700">
          {problem}
        </p>
      )}
      <p className="text-xs text-neutral-500">
        Without a connection a photo is kept on this device and sent when you
        are online.
      </p>
      {viewing && (
        <PhotoViewer
          photos={photos}
          startId={viewing}
          title={title}
          onClose={() => {
            setViewing(null);
            opener.current?.focus();
          }}
        />
      )}
    </section>
  );
}

// A photo that is still on this device: its own preview, and why it has not been sent.
function WaitingThumb({
  photo,
  title,
  number,
}: {
  photo: WaitingPhoto;
  title: string;
  number: number; // its place in the strip, so that each Remove has its own name
}) {
  const state = photo.error ? "not sent" : "waiting to send";
  const [url, setUrl] = useState("");
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (typeof URL.createObjectURL !== "function") return;
    const made = URL.createObjectURL(photo.blob);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [photo.blob]);

  function drop() {
    const text = photo.error
      ? "Remove this photo from this device? The server did not take it."
      : "Remove this photo from this device? It has not been sent yet.";
    if (!window.confirm(text)) return;
    removeWaitingPhoto(photo.id).catch(() =>
      setProblem("The photo could not be removed. Try again."),
    );
  }

  return (
    <li className="w-24 shrink-0 space-y-1">
      {url ? (
        <img
          src={url}
          alt={`${title} (${state})`}
          width={64}
          height={64}
          className={`size-16 rounded-md border object-cover ${photo.error ? "" : "opacity-70"}`}
        />
      ) : (
        <div className="size-16 rounded-md border bg-neutral-100" />
      )}
      <p
        role="status" // the change to "Not sent." is read out
        className={`text-xs ${photo.error ? "text-red-700" : "text-neutral-500"}`}
      >
        {photo.error ? `Not sent. ${photo.error}` : "Waiting to send"}
      </p>
      {problem && (
        <p role="alert" className="text-xs text-red-700">
          {problem}
        </p>
      )}
      <button
        type="button"
        className="text-xs underline"
        aria-label={`Remove photo ${number}, ${state}`}
        onClick={drop}
      >
        Remove
      </button>
    </li>
  );
}

// A photo at full size over the page: next and previous, make first, delete.
function PhotoViewer({
  photos,
  startId,
  title,
  onClose,
}: {
  photos: PhotoOut[];
  startId: string;
  title: string;
  onClose: () => void;
}) {
  const [id, setId] = useState(startId);
  const [problem, setProblem] = useState("");
  const remove = useDeletePhoto();
  const first = useMakeFirst(photos[0]?.item_id ?? "");
  const index = Math.max(
    0,
    photos.findIndex((p) => p.id === id),
  );
  const photo = photos[index];
  const close = useRef(onClose);
  close.current = onClose;
  const dialog = useRef<HTMLDivElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    closeBtn.current?.focus(); // keyboard and screen reader users start inside the viewer
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close.current();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // The photo was deleted (here or on another device): nothing left to show.
  useEffect(() => {
    if (!photo) close.current();
  }, [photo]);
  if (!photo) return null;

  function drop() {
    if (!window.confirm("Delete this photo?")) return;
    setProblem("");
    const next = photos[index + 1] ?? photos[index - 1];
    remove.mutate(photo.id, {
      onSuccess: () => (next ? setId(next.id) : onClose()),
      onError: (e) => setProblem(photoProblem(e)),
    });
  }

  function makeFirst() {
    setProblem("");
    first.mutate(
      { first: photo.id, all: photos },
      { onError: (e) => setProblem(photoProblem(e)) },
    );
  }

  // Tab and Shift+Tab wrap inside the viewer; the page behind is not reachable.
  function trap(e: React.KeyboardEvent) {
    if (e.key !== "Tab" || !dialog.current) return;
    const stops = [
      ...dialog.current.querySelectorAll<HTMLElement>("button:not(:disabled)"),
    ];
    if (stops.length === 0) return;
    const at = stops.indexOf(document.activeElement as HTMLElement);
    const last = stops.length - 1;
    if (e.shiftKey && at <= 0) {
      e.preventDefault();
      stops[last].focus();
    } else if (!e.shiftKey && (at === -1 || at === last)) {
      e.preventDefault();
      stops[0].focus();
    }
  }

  const busy = remove.isPending || first.isPending;
  return (
    <div
      ref={dialog}
      role="dialog"
      aria-modal="true"
      aria-label="Photo"
      onKeyDown={trap}
      className="fixed inset-0 z-[60] flex flex-col gap-2 bg-black p-3 text-white"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto text-sm">
          {title}: photo {index + 1} of {photos.length}
        </span>
        <button
          type="button"
          className={`${secondaryBtn} bg-white text-black`}
          disabled={index === 0}
          onClick={() => setId(photos[index - 1].id)}
        >
          Previous
        </button>
        <button
          type="button"
          className={`${secondaryBtn} bg-white text-black`}
          disabled={index === photos.length - 1}
          onClick={() => setId(photos[index + 1].id)}
        >
          Next
        </button>
        <button
          type="button"
          className={`${secondaryBtn} bg-white text-black`}
          disabled={busy || index === 0}
          onClick={makeFirst}
        >
          Make first
        </button>
        <button
          type="button"
          className={`${secondaryBtn} bg-white text-red-700`}
          disabled={busy}
          onClick={drop}
        >
          Delete photo
        </button>
        <button
          ref={closeBtn}
          type="button"
          className={`${secondaryBtn} bg-white text-black`}
          onClick={onClose}
        >
          Close
        </button>
      </div>
      {problem && (
        <p role="alert" className="text-sm text-red-300">
          {problem}
        </p>
      )}
      <div className="flex min-h-0 flex-1 items-center justify-center">
        <img
          src={photo.url}
          alt={`${title} (${index + 1} of ${photos.length})`}
          width={photo.width}
          height={photo.height}
          className="max-h-full max-w-full object-contain"
        />
      </div>
    </div>
  );
}

// The first photo of an item as a small square, or nothing.
export function Thumb({
  photo,
  size = 40,
}: {
  photo?: PhotoOut;
  size?: number;
}) {
  if (!photo) return null;
  return (
    <img
      src={photo.url}
      alt=""
      width={size}
      height={size}
      loading="lazy"
      className="shrink-0 rounded-md border object-cover"
      style={{ width: size, height: size }}
    />
  );
}

// The same, for a row of a list.
export function ListThumb({ itemId, size }: { itemId: string; size?: number }) {
  return <Thumb photo={useFirstPhoto(itemId)} size={size} />;
}
