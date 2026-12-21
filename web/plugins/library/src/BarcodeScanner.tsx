import { useEffect, useRef, useState } from "react";
import { DecoderLoadError, type Detect, loadDecoder } from "./decoder";
import { classifyCodes, pickIsbn, type ScannedCode } from "./lib";
import { primaryBtn, secondaryBtn } from "./ui";

const NO_ISBN =
  "No ISBN barcode found. The ISBN is the barcode starting with 978 or 979.";
const NO_CODE =
  "No barcode found. It is the 13-digit one; the 8-digit JAN is typed.";
const LOAD_FAILED =
  "The scanner failed to load. Check your connection and try again.";
const SCAN_MS = 220;

// Camera access needs HTTPS or localhost; the photo inputs work anywhere.
const canUseCamera = () =>
  window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;

interface Props {
  // The code found; with `any` also what it is (without, it is an ISBN).
  onDetected: (code: string, scanned?: ScannedCode) => void;
  onClose: () => void;
  // any: an ISBN (978/979), a JAN (45/49) or another EAN-13, as classifyCodes says.
  any?: boolean;
}

export default function BarcodeScanner({ onDetected, onClose, any }: Props) {
  const [message, setMessage] = useState("");
  const [live, setLive] = useState(false);
  const [busy, setBusy] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const decoder = useRef<Promise<Detect> | null>(null);
  const starting = useRef(false);
  const gone = useRef(false);

  function stopCamera() {
    stream.current?.getTracks().forEach((t) => {
      t.stop();
    });
    stream.current = null;
  }

  function stopLive() {
    stopCamera();
    setLive(false);
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: stopCamera only touches a ref
  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
      stopCamera();
    };
  }, []);

  function detector(): Promise<Detect> {
    // the decoder (and its wasm) load on first use
    decoder.current ??= loadDecoder();
    return decoder.current;
  }

  // Whether the decoder failed to load; if so, drop it so the next try reloads.
  function failedToLoad(e: unknown): boolean {
    if (!(e instanceof DecoderLoadError)) return false;
    decoder.current = null;
    return true;
  }

  function pick(values: string[]): ScannedCode | null {
    if (any) return classifyCodes(values);
    const isbn = pickIsbn(values);
    return isbn ? { kind: "isbn", code: isbn } : null;
  }

  function found(hit: ScannedCode) {
    stopLive();
    if (any) onDetected(hit.code, hit);
    else onDetected(hit.code);
    onClose();
  }

  async function scanFile(file: File | undefined) {
    if (!file) return;
    setMessage("");
    setBusy(true);
    try {
      const detect = await detector();
      const bitmap = await createImageBitmap(file);
      let values: string[];
      try {
        values = await detect(bitmap);
      } finally {
        bitmap.close?.();
      }
      if (gone.current) return;
      const hit = pick(values);
      if (hit) found(hit);
      else setMessage(any ? NO_CODE : NO_ISBN);
    } catch (e) {
      const text = failedToLoad(e) ? LOAD_FAILED : "Could not read that image.";
      if (!gone.current) setMessage(text);
    } finally {
      if (!gone.current) setBusy(false);
    }
  }

  async function startCamera() {
    // a double tap must not open a second stream over the first
    if (starting.current || stream.current) return;
    starting.current = true;
    setMessage("");
    let s: MediaStream;
    try {
      s = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment" },
        audio: false,
      });
    } catch (e) {
      const name = (e as { name?: string }).name;
      setMessage(
        name === "NotAllowedError" || name === "SecurityError"
          ? "Camera permission was denied. Allow it, or use a photo instead."
          : name === "NotFoundError" || name === "OverconstrainedError"
            ? "No camera found. Use a photo instead."
            : "Could not start the camera. Use a photo instead.",
      );
      return;
    } finally {
      starting.current = false;
    }
    if (gone.current || document.hidden) {
      s.getTracks().forEach((t) => {
        t.stop();
      });
      return;
    }
    stream.current = s;
    setLive(true);
  }

  // Attach the stream and decode a frame every SCAN_MS while live.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the loop restarts only when live changes
  useEffect(() => {
    if (!live) return;
    const el = video.current;
    const s = stream.current;
    if (!el || !s) return;
    el.srcObject = s;
    Promise.resolve(el.play?.()).catch(() => {});
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const onVisibility = () => {
      if (document.hidden) stopLive();
    };
    document.addEventListener("visibilitychange", onVisibility);
    async function tick() {
      try {
        const detect = await detector();
        if (stopped) return;
        if (el && el.readyState >= 2) {
          const hit = pick(await detect(el));
          if (stopped) return;
          if (hit) {
            found(hit);
            return;
          }
        }
      } catch (e) {
        if (failedToLoad(e) && !stopped) {
          stopLive();
          setMessage(LOAD_FAILED);
          return;
        }
        // a bad frame is not fatal; try the next one
      }
      if (!stopped) timer = setTimeout(tick, SCAN_MS);
    }
    tick();
    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisibility);
      clearTimeout(timer);
    };
  }, [live]);

  function close() {
    stopLive();
    onClose();
  }

  const photoInput = (label: string, capture: boolean) => (
    <label className={`${secondaryBtn} cursor-pointer`}>
      {label}
      <input
        type="file"
        accept="image/*"
        {...(capture ? { capture: "environment" } : {})}
        className="sr-only"
        disabled={busy}
        onChange={(e) => {
          scanFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
    </label>
  );

  return (
    <div className="space-y-3">
      {live && (
        <video
          ref={video}
          className="aspect-video w-full rounded-md border bg-black object-cover"
          muted
          playsInline
          aria-label="Camera preview"
        />
      )}
      <div className="flex flex-wrap gap-2">
        {canUseCamera() && !live && (
          <button type="button" className={primaryBtn} onClick={startCamera}>
            Live camera
          </button>
        )}
        {photoInput("Take photo", true)}
        {photoInput("From library", false)}
        <button type="button" className={secondaryBtn} onClick={close}>
          Cancel
        </button>
      </div>
      {busy && <p role="status">Reading...</p>}
      {message && (
        <p role="alert" className="text-sm text-red-700">
          {message}
        </p>
      )}
    </div>
  );
}
