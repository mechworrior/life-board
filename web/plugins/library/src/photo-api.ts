// Photos of an item (online only: the offline queue for them comes later).
import { ApiError, type PhotoOut, unwrap } from "@lifeboard/api-client";
import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api } from "./items";
import { PhotoError } from "./photos";

const KEY = ["library", "photos"] as const;

export type Photos = ReadonlyMap<string, PhotoOut[]>;
const NONE: PhotoOut[] = [];

// Every live photo, in one request: the item lists show the first of each item.
// An error (offline) leaves the lists as they are, without photos.
export function usePhotos() {
  return useQuery({
    queryKey: KEY,
    networkMode: "always",
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: async (): Promise<Photos> => {
      const byItem = new Map<string, PhotoOut[]>();
      for (const p of unwrap(await api().GET("/api/library/photos")).photos)
        byItem.set(p.item_id, [...(byItem.get(p.item_id) ?? []), p]);
      return byItem;
    },
  });
}

export function usePhotosOf(itemId: string): PhotoOut[] {
  return usePhotos().data?.get(itemId) ?? NONE;
}

/** The first photo of the item, for a list. */
export function useFirstPhoto(itemId: string): PhotoOut | undefined {
  return usePhotosOf(itemId)[0];
}

const refetch = (qc: QueryClient) => qc.invalidateQueries({ queryKey: KEY });

export function useUploadPhoto(itemId: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always", // offline: fail now and say so
    mutationFn: async (photo: Blob): Promise<PhotoOut> => {
      const form = new FormData();
      form.append("file", photo, "photo.jpg");
      return unwrap(
        await api().POST("/api/library/items/{item_id}/photos", {
          params: { path: { item_id: itemId } },
          body: { file: "" }, // the form below is what is sent
          bodySerializer: () => form,
        }),
      );
    },
    onSuccess: () => refetch(qc),
  });
}

export function useDeletePhoto() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async (photoId: string) => {
      const res = await api().DELETE("/api/library/photos/{photo_id}", {
        params: { path: { photo_id: photoId } },
      });
      // Already gone (another device deleted it): the photo is gone either way.
      if (!res.response.ok && res.response.status !== 404)
        throw new ApiError(res.response.status, res.error);
    },
    onSuccess: () => refetch(qc),
  });
}

/** Puts `first` at the front of the item's photos. */
export function useMakeFirst(itemId: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async (vars: { first: string; all: PhotoOut[] }) => {
      const photo_ids = [
        vars.first,
        ...vars.all.map((p) => p.id).filter((id) => id !== vars.first),
      ];
      return unwrap(
        await api().PUT("/api/library/items/{item_id}/photos/order", {
          params: { path: { item_id: itemId } },
          body: { photo_ids },
        }),
      );
    },
    onSuccess: () => refetch(qc),
  });
}

/** What to tell the user about a failed photo request. */
export function photoProblem(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = (error.detail as { detail?: unknown } | undefined)?.detail;
    if (error.status === 413) return "That photo is too large (8 MB at most).";
    if (error.status === 409)
      return typeof detail === "string" ? detail : "Too many photos.";
    if (error.status === 404)
      return "The server does not have this item yet. Save it first, then add photos.";
    if (error.status === 422 && typeof detail === "string")
      return `The server refused the photo: ${detail}.`;
    return "The server could not take the photo.";
  }
  if (error instanceof PhotoError) return error.message;
  return "Photos need a connection to the server. Try again when you are online.";
}
