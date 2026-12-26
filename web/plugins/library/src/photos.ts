// Making a photo small enough on the device, before it is sent (docs/plugins/ani-colle.md, step 5).
// The browser decodes it, so any format it can show works, whatever the server accepts.

export const MAX_SIDE = 1600; // the long side, in pixels
export const QUALITY = 0.85;
export const PHOTOS_PER_ITEM = 20; // the server's cap

/** The photo could not be read or prepared; the message is for the user. */
export class PhotoError extends Error {}

export interface Size {
  width: number;
  height: number;
}

/** The size that fits the long side into `max`, never larger than the original. */
export function fitWithin({ width, height }: Size, max = MAX_SIDE): Size {
  const scale = Math.min(1, max / Math.max(width, height));
  return {
    width: Math.max(1, Math.round(width * scale)),
    height: Math.max(1, Math.round(height * scale)),
  };
}

interface Bitmap extends Size {
  close?: () => void;
}
interface Context {
  fillStyle: string;
  imageSmoothingQuality: string;
  fillRect: (x: number, y: number, w: number, h: number) => void;
  drawImage: (img: never, x: number, y: number, w: number, h: number) => void;
}
interface Canvas extends Size {
  getContext: (type: "2d") => Context | null;
  toBlob: (
    done: (blob: Blob | null) => void,
    type: string,
    quality: number,
  ) => void;
}

/** What the resize needs from the browser; a test passes its own. */
export interface Env {
  createBitmap: (file: Blob, orientation: boolean) => Promise<Bitmap>;
  createCanvas: (width: number, height: number) => Canvas;
}

export const browserEnv: Env = {
  createBitmap: (file, orientation) =>
    orientation
      ? createImageBitmap(file, { imageOrientation: "from-image" })
      : createImageBitmap(file),
  createCanvas: (width, height) => {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    return canvas as unknown as Canvas;
  },
};

// The camera's rotation (EXIF) is applied while decoding, so the pixels come out upright and
// the JPEG written below carries no EXIF at all (also no location). A browser that does not know
// the option decodes upright by default.
async function decode(file: Blob, env: Env): Promise<Bitmap> {
  try {
    return await env.createBitmap(file, true);
  } catch (first) {
    if (!(first instanceof TypeError)) throw first;
    return env.createBitmap(file, false);
  }
}

/** The photo as a JPEG of at most `max` pixels on its long side. */
export async function resizePhoto(
  file: Blob,
  env: Env = browserEnv,
  max = MAX_SIDE,
  quality = QUALITY,
): Promise<Blob> {
  let bitmap: Bitmap;
  try {
    bitmap = await decode(file, env);
  } catch {
    throw new PhotoError("This file could not be read as a photo.");
  }
  try {
    const { width, height } = fitWithin(bitmap, max);
    const canvas = env.createCanvas(width, height);
    const context = canvas.getContext("2d");
    if (!context) throw new PhotoError("This device cannot resize photos.");
    context.fillStyle = "#fff"; // a transparent PNG becomes white, not black
    context.fillRect(0, 0, width, height);
    context.imageSmoothingQuality = "high";
    context.drawImage(bitmap as never, 0, 0, width, height);
    const blob = await new Promise<Blob | null>((done) =>
      canvas.toBlob(done, "image/jpeg", quality),
    );
    if (!blob || blob.size === 0)
      throw new PhotoError("The photo could not be prepared.");
    return blob;
  } finally {
    bitmap.close?.();
  }
}

/** The multipart form of an upload. The id is the photo's own: sending the same one again, as the
 * queue may after a lost answer, adds nothing on the server. */
export function photoForm(id: string, photo: Blob): FormData {
  const form = new FormData();
  form.append("id", id);
  form.append("file", photo, "photo.jpg");
  return form;
}
