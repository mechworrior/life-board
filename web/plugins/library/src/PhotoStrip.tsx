import type { LibraryItemOut, PhotoOut } from "@lifeboard/api-client";
import { useEffect, useRef, useState } from "react";
import {
  photoProblem,
  useDeletePhoto,
  useFirstPhoto,
  useMakeFirst,
  usePhotosOf,
  useUploadPhoto,
} from "./photo-api";
import { PHOTOS_PER_ITEM, resizePhoto } from "./photos";
import { itemTitle, secondaryBtn } from "./ui";

// A phone has a camera to open straight from the form; a desktop only has a file chooser.
const hasCamera = () =>
  typeof window.matchMedia === "function" &&
  window.matchMedia("(pointer: coarse)").matches;

// The photos of one item: a strip of thumbnails, a viewer on tap, and buttons to add. Photos
// need the server (the offline queue for them comes later), so offline it says so.
export function PhotoStrip({
  item,
  unsent,
}: {
  item: LibraryItemOut;
  // The item is still waiting on this device: the server has no row to attach a photo to.
  unsent?: boolean;
}) {
  const photos = usePhotosOf(item.id);
  const upload = useUploadPhoto(item.id);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null); // the thumbnail to give focus back to
  const files = useRef<HTMLInputElement>(null);
  const camera = useRef<HTMLInputElement>(null);
  const deleted = item.deleted_at !== null;
  const full = photos.length >= PHOTOS_PER_ITEM;
  const blocked = unsent
    ? "Photos can be added once this item has reached the server."
    : deleted
      ? "This item has been deleted."
      : full
        ? `An item holds at most ${PHOTOS_PER_ITEM} photos.`
        : "";

  async function add(chosen: FileList | null) {
    if (!chosen || chosen.length === 0) return;
    setProblem("");
    setBusy(true);
    const room = Math.max(0, PHOTOS_PER_ITEM - photos.length);
    const take = [...chosen].slice(0, room);
    const left = chosen.length - take.length;
    let added = 0;
    try {
      for (const file of take) {
        await upload.mutateAsync(await resizePhoto(file));
        added += 1;
      }
      if (left > 0)
        setProblem(
          `Only ${take.length} more ${take.length === 1 ? "photo fits" : "photos fit"}; ${left} ${left === 1 ? "was" : "were"} not added.`,
        );
    } catch (error) {
      const base = photoProblem(error);
      setProblem(
        added > 0
          ? `${base} ${added} ${added === 1 ? "photo was" : "photos were"} added before it failed.`
          : base,
      );
    } finally {
      setBusy(false);
      for (const input of [files.current, camera.current])
        if (input) input.value = ""; // the same file can be chosen again
    }
  }

  const title = itemTitle(item);
  return (
    <section className="space-y-2" aria-label="Photos">
      <p className="text-sm font-medium">Photos</p>
      {photos.length > 0 && (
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
      {blocked && <p className="text-xs text-neutral-500">{blocked}</p>}
      {problem && (
        <p role="alert" className="text-sm text-red-700">
          {problem}
        </p>
      )}
      <p className="text-xs text-neutral-500">
        Photos need a connection to the server; they are not kept on this
        device.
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
